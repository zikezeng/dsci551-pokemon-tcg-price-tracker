#!/usr/bin/env python3
"""
DSCI 551 Project - Step 06: Create the schema and load every table.

Reproducible from an empty server: this script drops and recreates the
database from sql/01_schema.sql, then bulk-loads the processed CSVs in
foreign-key order.

Loading strategy: LOAD DATA LOCAL INFILE where the server allows it (fastest
path for the ~2M-row fact table), otherwise chunked multi-row INSERT. Both
paths are reported so the report can state how the data was loaded.

Usage:  python3 src/06_load_mysql.py
        python3 src/06_load_mysql.py --skip-schema     # reload data only
"""
import argparse, csv, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROC = os.path.join(ROOT, "data", "processed")
RAW  = os.path.join(ROOT, "data", "raw")
SQL  = os.path.join(ROOT, "sql")


def find_csv(fname):
    """Locate a load file. Steps 04/05 write to data/processed/; step 03
    (PokeAPI) writes to data/raw/, so both directories are searched."""
    for d in (PROC, RAW):
        fp = os.path.join(d, fname)
        if os.path.exists(fp):
            return fp
    return None
csv.field_size_limit(10 ** 7)

# table -> (csv file, columns in CSV order, columns that must become NULL when empty)
LOADS = [
    ("card_set",     "card_set_with_group.csv",
     ["set_id", "name", "series", "release_date", "printed_total", "total", "tcg_group_id"],
     ["printed_total", "total", "tcg_group_id"]),
    ("pokemon",      "pokemon.csv",
     ["dex_number", "name", "primary_type", "secondary_type", "generation"],
     ["primary_type", "secondary_type", "generation"]),
    ("card",         "card.csv",
     ["card_id", "set_id", "name", "number", "rarity", "supertype",
      "subtypes", "types", "artist", "hp", "regulation_mark"],
     ["rarity", "subtypes", "types", "artist", "hp", "regulation_mark"]),
    ("card_pokemon", "card_pokemon.csv", ["card_id", "dex_number"], []),
    ("printing",     "printing.csv",
     ["printing_id", "card_id", "product_id", "printing_name"], ["card_id"]),
    ("price_history", "price_history.csv",
     ["printing_id", "price_date", "low_price", "mid_price", "high_price",
      "market_price", "direct_low_price"],
     ["low_price", "mid_price", "high_price", "market_price", "direct_low_price"]),
]


def run_schema(cfg):
    path = os.path.join(SQL, "01_schema.sql")
    print(f"[schema] applying {path}")
    sql = open(path, encoding="utf-8").read()
    # strip comments, then split on ';'
    sql = re.sub(r"^\s*--.*$", "", sql, flags=re.M)
    stmts = [s.strip() for s in sql.split(";") if s.strip()]
    conn = db.connect(with_db=False)
    try:
        with conn.cursor() as cur:
            for s in stmts:
                cur.execute(s)
                if s.lower().startswith("select"):
                    rows = cur.fetchall()
                    print(f"[schema] baseline index list: {len(rows)} index columns")
    finally:
        conn.close()
    print("[schema] done")


def load_infile(conn, table, path, cols, nullable):
    """LOAD DATA LOCAL INFILE, mapping empty CSV fields to NULL."""
    vars_ = [f"@{c}" for c in cols]
    sets = []
    for c in cols:
        sets.append(f"{c} = NULLIF(@{c}, '')" if c in nullable else f"{c} = @{c}")
    stmt = (f"LOAD DATA LOCAL INFILE %s INTO TABLE {table} "
            f"FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '\"' "
            f"LINES TERMINATED BY '\\n' IGNORE 1 LINES "
            f"({', '.join(vars_)}) SET {', '.join(sets)}")
    with conn.cursor() as cur:
        cur.execute(stmt, (path,))
    return True


def load_insert(conn, table, path, cols, nullable, chunk=20000):
    """Fallback: chunked multi-row INSERT."""
    nullset = set(nullable)
    ph = ", ".join(["%s"] * len(cols))
    stmt = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({ph})"
    n = 0
    with open(path, encoding="utf-8") as f, conn.cursor() as cur:
        rd = csv.DictReader(f)
        batch = []
        for r in rd:
            batch.append(tuple((r[c] or None) if c in nullset else r[c] for c in cols))
            if len(batch) >= chunk:
                cur.executemany(stmt, batch); conn.commit()
                n += len(batch); batch = []
                print(f"    {n:,} rows ...", end="\r")
        if batch:
            cur.executemany(stmt, batch); conn.commit(); n += len(batch)
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-schema", action="store_true")
    args = ap.parse_args()

    resolved = {f: find_csv(f) for _t, f, _c, _n in LOADS}
    missing = [f for f, fp in resolved.items() if fp is None]
    if missing:
        sys.exit(f"[error] cannot find these load files in data/processed/ or "
                 f"data/raw/: {missing}\n"
                 f"        run the earlier pipeline steps first")

    if not args.skip_schema:
        run_schema(None)

    # try to enable LOAD DATA LOCAL INFILE on the server
    can_infile = False
    probe = db.connect(with_db=False)
    try:
        with probe.cursor() as cur:
            try:
                cur.execute("SET GLOBAL local_infile = 1")
                can_infile = True
            except Exception as e:
                print(f"[load] cannot enable local_infile ({e}); using INSERT fallback")
    finally:
        probe.close()

    conn = db.connect(local_infile=can_infile, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            cur.execute("SET UNIQUE_CHECKS = 0")
        conn.commit()

        for table, fname, cols, nullable in LOADS:
            path = resolved[fname]
            size = os.path.getsize(path) / 1e6
            print(f"[load] {table:<14} <- {fname} ({size:.1f} MB)")
            t0 = time.time()
            if can_infile:
                try:
                    load_infile(conn, table, path, cols, nullable)
                    conn.commit()
                except Exception as e:
                    print(f"    LOAD DATA failed ({e}); falling back to INSERT")
                    conn.rollback()
                    load_insert(conn, table, path, cols, nullable)
            else:
                load_insert(conn, table, path, cols, nullable)
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM {table}")
                n = cur.fetchone()[0]
            print(f"    {n:,} rows in {time.time() - t0:.1f}s")

        with conn.cursor() as cur:
            cur.execute("SET FOREIGN_KEY_CHECKS = 1")
            cur.execute("SET UNIQUE_CHECKS = 1")
            cur.execute("ANALYZE TABLE card_set, card, pokemon, card_pokemon, "
                        "printing, price_history")
        conn.commit()

        print("\n[size] on-disk size per table (information_schema estimate):")
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_name, table_rows,
                       ROUND(data_length/1024/1024, 1)  AS data_mb,
                       ROUND(index_length/1024/1024, 1) AS index_mb
                FROM information_schema.tables
                WHERE table_schema = DATABASE()
                ORDER BY data_length DESC""")
            print(f"    {'table':<16}{'rows':>12}{'data MB':>10}{'index MB':>10}")
            tot_d = tot_i = 0
            for t, r, d, i in cur.fetchall():
                d = d or 0; i = i or 0
                tot_d += float(d); tot_i += float(i)
                print(f"    {t:<16}{(r or 0):>12,}{d:>10}{i:>10}")
            print(f"    {'TOTAL':<16}{'':>12}{tot_d:>10.1f}{tot_i:>10.1f}")
    finally:
        conn.close()
    print("\n[done] database loaded. Next: sql/queries/ and sql/experiments/")


if __name__ == "__main__":
    main()
