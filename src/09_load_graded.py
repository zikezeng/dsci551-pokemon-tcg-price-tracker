#!/usr/bin/env python3
"""DSCI 551 Project - Step 09: load data/raw/graded_sale.csv into graded_sale.

Kept separate from step 06 because the graded data comes from a different
source with a different refresh cadence, and because the table can be
reloaded without rebuilding the 2M-row fact table.
"""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC  = os.path.join(ROOT, "data", "raw", "graded_sale.csv")


def main():
    if not os.path.exists(SRC):
        sys.exit(f"missing {SRC} - run src/08_fetch_graded.py first")
    conn = db.connect(autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT card_id FROM card")
            known = {r[0] for r in cur.fetchall()}
            cur.execute("DELETE FROM graded_sale")
            rows, skipped = [], 0
            with open(SRC, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r["card_id"] not in known:
                        skipped += 1
                        continue
                    rows.append((r["card_id"], r["grader"], r["grade"], r["sale_date"],
                                 r["avg_price"] or None, r["sale_count"] or None))
            # REPLACE: the same (card, grader, grade, date) may appear twice
            cur.executemany("REPLACE INTO graded_sale (card_id, grader, grade, "
                            "sale_date, avg_price, sale_count) VALUES (%s,%s,%s,%s,%s,%s)",
                            rows)
            conn.commit()
            cur.execute("SELECT COUNT(*), COUNT(DISTINCT card_id) FROM graded_sale")
            n, nc = cur.fetchone()
        print(f"[done] graded_sale: {n:,} rows covering {nc} cards"
              + (f" ({skipped} rows skipped: card not in scope)" if skipped else ""))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
