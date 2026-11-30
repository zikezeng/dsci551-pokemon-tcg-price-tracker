#!/usr/bin/env python3
"""
DSCI 551 Project - Step 10: targeted follow-ups to the main experiments.

Step 07 produced three results that cannot be interpreted from the summary
table alone. This script answers each one directly.

D1  The E3 plan flip. Between a $0.25 and a $1.00 budget the optimizer stops
    using idx_ph_date_market and reverts to the baseline plan. Two things must
    be established: the actual selectivity at each budget, and whether the
    optimizer was RIGHT to switch -- answered by forcing the index with
    FORCE INDEX and comparing measured time against the plan it chose freely.

D2  The E4 sort anatomy. The baseline plan contains TWO sorts (one to
    implement GROUP BY artist, one for ORDER BY the aggregate) and reported
    Sort_merge_passes = 1, i.e. the sort spilled and merged -- external
    sorting. This measures whether INDEX(card.artist) removes the grouping
    sort, and what happens to the spill when sort_buffer_size changes.

D3  The E5 non-result. All three designs produced an IDENTICAL plan, so the
    75.6 -> 97.2 ms spread cannot be attributed to the plan. This re-runs it
    with more repetitions to establish whether the difference is real or
    measurement noise.

Output: results/deepdive.md  (+ raw plans in results/deepdive/)
"""
import os, re, statistics, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES  = os.path.join(ROOT, "results")
RAWD = os.path.join(RES, "deepdive")

IDX_DATE_MARKET = ("idx_ph_date_market",
                   "CREATE INDEX idx_ph_date_market ON price_history (price_date, market_price)")
IDX_ARTIST = ("idx_card_artist", "CREATE INDEX idx_card_artist ON card (artist)")

Q5 = """
SELECT c.name, s.name AS set_name, c.rarity, p.printing_name, ph.market_price
FROM   price_history ph{force}
JOIN   printing p ON p.printing_id = ph.printing_id
JOIN   card     c ON c.card_id     = p.card_id
JOIN   card_set s ON s.set_id      = c.set_id
WHERE  ph.price_date    = @as_of
  AND  ph.market_price <= {budget}
ORDER BY ph.market_price ASC
LIMIT 50
"""

Q4 = """
SELECT c.artist, COUNT(DISTINCT c.card_id) AS cards,
       ROUND(AVG(ph.market_price),2) AS avg_price
FROM   card c
JOIN   printing p ON p.card_id = c.card_id
JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
WHERE  c.artist IS NOT NULL AND ph.market_price IS NOT NULL
GROUP BY c.artist
HAVING cards >= 10
ORDER BY avg_price DESC
LIMIT 20
"""

Q3 = """
SELECT pk.dex_number, pk.name AS pokemon, COUNT(DISTINCT c.card_id) AS cards,
       ROUND(MAX(ph.market_price),2) AS most_expensive
FROM   pokemon pk
JOIN   card_pokemon  cp ON cp.dex_number  = pk.dex_number
JOIN   card          c  ON c.card_id      = cp.card_id
JOIN   printing      p  ON p.card_id      = c.card_id
JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
WHERE  ph.market_price IS NOT NULL
GROUP BY pk.dex_number, pk.name
HAVING cards >= 3
ORDER BY most_expensive DESC
LIMIT 25
"""

BUDGETS = [0.10, 0.25, 0.40, 0.50, 0.75, 1.00, 1.50, 2.00, 5.00, 20.00, 100.00, 1000.00]


def params(cur):
    cur.execute("SET @as_of = (SELECT MAX(price_date) FROM price_history)")


def has_index(cur, table, name):
    cur.execute("""SELECT COUNT(*) FROM information_schema.statistics
                   WHERE table_schema=DATABASE() AND table_name=%s AND index_name=%s""",
                (table, name))
    return cur.fetchone()[0] > 0


def ensure_index(cur, table, name, ddl):
    if not has_index(cur, table, name):
        cur.execute(ddl)
        cur.execute(f"ANALYZE TABLE {table}"); cur.fetchall()


def drop_index(cur, table, name):
    if has_index(cur, table, name):
        try:
            cur.execute(f"DROP INDEX {name} ON {table}")
        except Exception as e:
            print(f"  [warn] could not drop {name}: {e}")


def timeit(cur, sql, runs=7):
    params(cur); cur.execute(sql); cur.fetchall()           # warm-up
    ts = []
    for _ in range(runs):
        params(cur)
        t0 = time.perf_counter(); cur.execute(sql); cur.fetchall()
        ts.append((time.perf_counter() - t0) * 1000)
    return statistics.median(ts), min(ts), max(ts), statistics.pstdev(ts)


def tree(cur, sql):
    params(cur); cur.execute("EXPLAIN FORMAT=TREE " + sql)
    return "\n".join(str(r[0]) for r in cur.fetchall())


def est_rows(cur, sql):
    """The optimizer's own row estimate and chosen key, from classic EXPLAIN."""
    params(cur); cur.execute("EXPLAIN " + sql)
    cols = [d[0] for d in cur.description]
    first = cur.fetchall()[0]
    d = dict(zip(cols, first))
    return d.get("key"), d.get("rows"), d.get("Extra") or ""


def handlers(cur, sql):
    params(cur); cur.execute("FLUSH STATUS")
    cur.execute(sql); cur.fetchall()
    cur.execute("""SHOW SESSION STATUS WHERE Variable_name IN
                   ('Handler_read_key','Handler_read_next','Handler_read_rnd_next',
                    'Sort_rows','Sort_merge_passes','Sort_scan',
                    'Created_tmp_tables','Created_tmp_disk_tables')""")
    return {k: int(v) for k, v in cur.fetchall()}


def plan_shape(t):
    """Plan structure with cost/row annotations stripped.

    Comparing raw EXPLAIN text is wrong: it embeds `(cost=... rows=...)`, which
    changes whenever statistics change, so two structurally identical plans
    always compare as different. Only the operator tree matters here.
    """
    t = re.sub(r"\s*\(cost=[^)]*\)", "", t)
    t = re.sub(r"\s*\(actual[^)]*\)", "", t)
    t = re.sub(r"rows=[\d.]+", "rows=N", t)
    return "\n".join(line.rstrip() for line in t.strip().splitlines())


def save(label, text):
    os.makedirs(RAWD, exist_ok=True)
    with open(os.path.join(RAWD, re.sub(r"[^A-Za-z0-9]+", "_", label) + ".txt"),
              "w", encoding="utf-8") as f:
        f.write(text)


def main():
    os.makedirs(RES, exist_ok=True); os.makedirs(RAWD, exist_ok=True)
    md = ["# Deep-dive follow-ups to the physical-design experiments\n"]
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()"); ver = cur.fetchone()[0]
            cur.execute("SELECT @@sort_buffer_size, @@innodb_buffer_pool_size")
            sb, bp = cur.fetchone()
            params(cur)
            cur.execute("SELECT COUNT(*) FROM price_history WHERE price_date=@as_of")
            today = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM price_history"); total = cur.fetchone()[0]
            md.append(f"MySQL `{ver}`; price_history {total:,} rows, {today:,} priced on "
                      f"the latest date; sort_buffer_size {int(sb)/1024:.0f} KB, "
                      f"buffer pool {int(bp)/1e6:.0f} MB.\n")

            # ============================================ D1
            print("D1  selectivity crossover + was the optimizer right?")
            md.append("\n## D1 — The E3 plan flip: selectivity, and whether the "
                      "optimizer was right to abandon the index\n")
            md.append("`idx_ph_date_market(price_date, market_price)` is present "
                      "throughout. Only the budget changes, so predicate selectivity "
                      "is the single variable. **free** = the plan MySQL chose on its "
                      "own; **forced** = the same query with "
                      "`FORCE INDEX(idx_ph_date_market)`.\n")
            ensure_index(cur, "price_history", *IDX_DATE_MARKET)

            md.append("| budget | rows matching | selectivity of the day | est. rows | key chosen (free) | free ms | forced ms | forced faster by | sort (free) |")
            md.append("|---:|---:|---:|---:|---|---:|---:|---:|:--:|")
            print(f"  {'budget':>9} {'match':>8} {'sel%':>7} {'free ms':>9} {'forced ms':>10}  key")
            d1rows = []
            for b in BUDGETS:
                params(cur)
                cur.execute("SELECT COUNT(*) FROM price_history "
                            "WHERE price_date=@as_of AND market_price <= %s", (b,))
                match = cur.fetchone()[0]
                sel = 100.0 * match / max(today, 1)

                free_sql = Q5.format(force="", budget=b)
                frc_sql  = Q5.format(force=" FORCE INDEX (idx_ph_date_market)", budget=b)
                key, er, extra = est_rows(cur, free_sql)
                fm, _, _, _ = timeit(cur, free_sql)
                xm, _, _, _ = timeit(cur, frc_sql)
                sortf = "yes" if "Sort:" in tree(cur, free_sql) else "no"
                ratio = fm / xm if xm else 0
                d1rows.append((b, match, sel, key, fm, xm, ratio))
                md.append(f"| ${b:,.2f} | {match:,} | {sel:.1f}% | {er:,} | "
                          f"`{key or 'none'}` | {fm:.1f} | {xm:.1f} | "
                          f"{'**' + format(ratio, '.1f') + 'x**' if ratio > 1.2 else f'{ratio:.1f}x'} | {sortf} |")
                print(f"  ${b:>8,.2f} {match:>8,} {sel:>6.1f}% {fm:>9.1f} {xm:>10.1f}  {key}")
                save(f"D1_budget_{b}_free", f"budget {b}\nfree plan, median {fm:.1f} ms\n"
                     f"handlers {handlers(cur, free_sql)}\n\n{tree(cur, free_sql)}")
                save(f"D1_budget_{b}_forced", f"budget {b}\nFORCE INDEX, median {xm:.1f} ms\n"
                     f"handlers {handlers(cur, frc_sql)}\n\n{tree(cur, frc_sql)}")

            flip = next((r for r in d1rows if r[3] != "idx_ph_date_market"), None)
            last_use = [r for r in d1rows if r[3] == "idx_ph_date_market"]
            md.append("")
            if flip and last_use:
                md.append(f"**Crossover.** The index is used up to a budget of "
                          f"${last_use[-1][0]:,.2f} ({last_use[-1][2]:.1f}% of the day's "
                          f"rows) and abandoned from ${flip[0]:,.2f} ({flip[2]:.1f}%) "
                          f"onward.")
            worst = max(d1rows, key=lambda r: r[6])
            if worst[6] > 1.2:
                md.append(f"\n**The optimizer's choice was not always the faster one.** "
                          f"At a budget of ${worst[0]:,.2f} the plan it chose freely ran "
                          f"in {worst[4]:.1f} ms while forcing the index ran in "
                          f"{worst[5]:.1f} ms — **{worst[6]:.1f}x faster than the plan it "
                          f"picked**. Discuss why: the cost model weighs the estimated "
                          f"number of random clustered-index lookups against a scan, and "
                          f"it cannot see that `ORDER BY market_price ... LIMIT 50` is "
                          f"satisfied by reading only the first entries of the index, so "
                          f"it overestimates the work the index plan implies.")
            else:
                md.append("\n**The optimizer's choice matched or beat the forced index at "
                          "every budget**, so the switch was justified by measurement and "
                          "not only by its own estimate.")
            md.append("")

            # ============================================ D2
            print("\nD2  sort anatomy and the external-sort spill")
            md.append("\n## D2 — E4 sort anatomy: which sort an index can remove, "
                      "and when the sort spills to disk\n")
            drop_index(cur, "price_history", IDX_DATE_MARKET[0])
            md.append("| design | median ms | `Sort: c.artist` present | `Sort: avg_price` present | Sort_rows | Sort_merge_passes | tmp tables on disk |")
            md.append("|---|---:|:--:|:--:|---:|---:|---:|")
            for label, build in (("baseline (no index on artist)", False),
                                 ("+ INDEX(card.artist)", True)):
                if build: ensure_index(cur, "card", *IDX_ARTIST)
                else:     drop_index(cur, "card", IDX_ARTIST[0])
                cur.execute("ANALYZE TABLE card, price_history"); cur.fetchall()
                t = tree(cur, Q4)
                m, _, _, _ = timeit(cur, Q4)
                h = handlers(cur, Q4)
                gsort = "yes" if re.search(r"Sort:\s*c\.artist", t) else "no"
                osort = "yes" if re.search(r"Sort:\s*avg_price", t) else "no"
                md.append(f"| {label} | {m:.1f} | {gsort} | {osort} | "
                          f"{h.get('Sort_rows',0):,} | {h.get('Sort_merge_passes',0)} | "
                          f"{h.get('Created_tmp_disk_tables',0)} |")
                print(f"  {label:<32} {m:>8.1f} ms  group-sort={gsort} order-sort={osort} "
                      f"merge_passes={h.get('Sort_merge_passes',0)}")
                save(f"D2_{label}", f"{label}\nmedian {m:.1f} ms\nhandlers {h}\n\n{t}")
            md.append("\n`Sort: avg_price` is present in **every** design: the sort key is "
                      "an aggregate that does not exist until grouping completes, so no "
                      "index can supply that order. A non-zero `Sort_merge_passes` means "
                      "the sort did not fit in `sort_buffer_size` and was completed by "
                      "merging runs — the external merge sort from class, observed rather "
                      "than assumed.\n")

            # sort buffer sensitivity.
            # The artist index must be REMOVED first: it eliminates the grouping
            # sort altogether, so with it in place there is no spill left to
            # observe and the sweep measures nothing. (An earlier version of this
            # script ran the sweep with the index still built and reported
            # merge_passes = 0 at every buffer size, which was an artefact.)
            drop_index(cur, "card", IDX_ARTIST[0])
            cur.execute("ANALYZE TABLE card"); cur.fetchall()
            md.append("### Does the spill follow `sort_buffer_size`?\n")
            md.append("Measured on the **baseline** design (no index on `card.artist`), "
                      "because the index removes the grouping sort entirely and with it "
                      "the spill.\n")
            md.append("| sort_buffer_size | median ms | Sort_rows | Sort_merge_passes |")
            md.append("|---|---:|---:|---:|")
            cur.execute("SELECT @@sort_buffer_size"); orig = cur.fetchone()[0]
            for size in (32768, 65536, 131072, 262144, 1048576, 8388608):
                cur.execute(f"SET SESSION sort_buffer_size = {size}")
                m, _, _, _ = timeit(cur, Q4, runs=5)
                h = handlers(cur, Q4)
                md.append(f"| {size//1024} KB | {m:.1f} | {h.get('Sort_rows',0):,} | "
                          f"{h.get('Sort_merge_passes',0)} |")
                print(f"  sort_buffer {size//1024:>5} KB -> {m:>7.1f} ms, "
                      f"merge_passes={h.get('Sort_merge_passes',0)}")
            cur.execute(f"SET SESSION sort_buffer_size = {orig}")
            md.append("")

            # ============================================ D3
            print("\nD3  is the E5 slowdown real, or noise?")
            md.append("\n## D3 — E5: the three designs produced an identical plan, "
                      "so is the timing difference real?\n")
            md.append("| design | median ms | min | max | std dev | plan identical to baseline |")
            md.append("|---|---:|---:|---:|---:|:--:|")
            base_tree = None
            for label, idx in (("baseline (PK + FK indexes only)", None),
                               ("+ INDEX(price_date)",
                                ("idx_ph_date", "CREATE INDEX idx_ph_date ON price_history (price_date)")),
                               ("+ INDEX(price_date, market_price)", IDX_DATE_MARKET)):
                drop_index(cur, "price_history", "idx_ph_date")
                drop_index(cur, "price_history", IDX_DATE_MARKET[0])
                if idx: ensure_index(cur, "price_history", *idx)
                cur.execute("ANALYZE TABLE price_history"); cur.fetchall()
                t = tree(cur, Q3)
                shape = plan_shape(t)
                if base_tree is None: base_tree = shape
                same = "yes" if shape == base_tree else "**no**"
                m, lo, hi, sd = timeit(cur, Q3, runs=11)
                md.append(f"| {label} | {m:.1f} | {lo:.1f} | {hi:.1f} | {sd:.1f} | {same} |")
                print(f"  {label:<36} {m:>7.1f} ms  (min {lo:.1f} max {hi:.1f} sd {sd:.1f})  same plan: {same}")
                save(f"D3_{label}", f"{label}\nmedian {m:.1f} ms min {lo:.1f} max {hi:.1f} "
                     f"sd {sd:.1f} n=11\n\n{t}")
            md.append("\n'Plan identical' compares the operator tree with cost and row "
                      "annotations stripped, so a plan counts as unchanged when its "
                      "structure is unchanged even though its estimates moved.\n\n"
                      "With eleven runs per design, the spread WITHIN a design is the "
                      "yardstick for the difference BETWEEN designs. Where the plans are "
                      "structurally identical and the gap is comparable to the standard "
                      "deviation, there is no index effect to report -- saying otherwise "
                      "would be reading noise as a result.\n")

            drop_index(cur, "price_history", "idx_ph_date")
            drop_index(cur, "price_history", IDX_DATE_MARKET[0])
            drop_index(cur, "card", IDX_ARTIST[0])
            print("\n[cleanup] back to baseline")
    finally:
        conn.close()

    out = "deepdive.md"
    with open(os.path.join(RES, out), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print(f"\n[done] results/{out} (+ raw plans in results/deepdive/)")


if __name__ == "__main__":
    main()
