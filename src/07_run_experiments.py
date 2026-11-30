#!/usr/bin/env python3
"""
DSCI 551 Project - Step 07: Physical-design experiments.

This script IS the project's Section F. For each experiment it walks the loop
the course guidelines describe:

    original query / physical design
        -> EXPLAIN / EXPLAIN ANALYZE
        -> interpret the plan
        -> propose an index change
        -> run again
        -> compare plan and measured performance
        -> explain why it changed

For every (experiment, physical design) pair it records:
  * the index set in place
  * EXPLAIN FORMAT=TREE               (the plan the optimizer chose)
  * EXPLAIN ANALYZE                   (actual rows and actual time per operator)
  * rows examined, via the optimizer's own estimate and handler counters
  * wall-clock time: median of N runs after a warm-up run
  * whether a sort was performed, and whether the index was used at all

Outputs:
  results/experiments/<exp>__<design>.txt    raw plans, one file per pair
  results/experiments_summary.md             the comparison tables for the report
  results/experiments_summary.csv            same numbers, machine-readable

MEASUREMENT HONESTY (state this in the report):
  InnoDB's buffer pool cannot be flushed without restarting the server, so
  these are WARM-CACHE measurements: one warm-up run is discarded and the
  median of the remaining runs is reported. That understates the benefit of
  indexes that mainly save physical I/O, so plan-level evidence (rows
  examined, access method, presence of a sort) is reported alongside the
  timings rather than relying on wall-clock time alone.

Usage:
    python3 src/07_run_experiments.py                 # everything
    python3 src/07_run_experiments.py --only E2       # one experiment
    python3 src/07_run_experiments.py --runs 7
"""
import argparse, csv, os, re, statistics, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES  = os.path.join(ROOT, "results")
RAWD = os.path.join(RES, "experiments")

# ---------------------------------------------------------------------------
# Query texts. @as_of / @d_then are set per connection before each run.
# ---------------------------------------------------------------------------
# Q1_JOINORDER: orders by a column of the JOINED table first, so the clustered
# index cannot supply the order and MySQL must sort.
Q1_JOINORDER = """
SELECT p.printing_name, ph.price_date, ph.market_price
FROM   printing p
JOIN   price_history ph ON ph.printing_id = p.printing_id
WHERE  p.card_id = 'sv3pt5-6'
  AND  ph.price_date >= @as_of - INTERVAL 180 DAY
ORDER BY p.printing_name, ph.price_date
"""

# Q1_CLUSTERED: same data, but scoped to ONE printing and ordered only by
# price_date -- exactly the clustered key's own order, so no sort is needed.
Q1_CLUSTERED = """
SELECT ph.price_date, ph.market_price
FROM   price_history ph
WHERE  ph.printing_id = (SELECT MIN(printing_id) FROM printing
                         WHERE card_id = 'sv3pt5-6')
  AND  ph.price_date >= @as_of - INTERVAL 180 DAY
ORDER BY ph.price_date
"""

Q2 = """
SELECT c.name, s.name AS set_name, p.printing_name,
       a.market_price AS price_then, b.market_price AS price_now,
       ROUND(100.0*(b.market_price-a.market_price)/a.market_price,1) AS pct_change
FROM   price_history a
JOIN   price_history b ON b.printing_id = a.printing_id AND b.price_date = @as_of
JOIN   printing p ON p.printing_id = a.printing_id
JOIN   card     c ON c.card_id     = p.card_id
JOIN   card_set s ON s.set_id      = c.set_id
WHERE  a.price_date   = @d_then
  AND  a.market_price >= 1.00
  AND  b.market_price IS NOT NULL
ORDER BY pct_change DESC
LIMIT 25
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

Q5 = """
SELECT c.name, s.name AS set_name, c.rarity, p.printing_name, ph.market_price
FROM   price_history ph
JOIN   printing p ON p.printing_id = ph.printing_id
JOIN   card     c ON c.card_id     = p.card_id
JOIN   card_set s ON s.set_id      = c.set_id
WHERE  ph.price_date    = @as_of
  AND  ph.market_price <= {budget}
ORDER BY ph.market_price ASC
LIMIT 50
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

# ---------------------------------------------------------------------------
# Experiments. Each design lists the indexes to have in place; the harness
# drops every non-baseline index before building the next design.
# ---------------------------------------------------------------------------
IDX = {
    "ph_date":            "CREATE INDEX idx_ph_date            ON price_history (price_date)",
    "ph_date_market":     "CREATE INDEX idx_ph_date_market     ON price_history (price_date, market_price)",
    "ph_market_date":     "CREATE INDEX idx_ph_market_date     ON price_history (market_price, price_date)",
    "ph_date_mkt_cover":  "CREATE INDEX idx_ph_date_mkt_cover  ON price_history (price_date, market_price, printing_id)",
    "card_artist":        "CREATE INDEX idx_card_artist        ON card (artist)",
}

EXPERIMENTS = [
    {
        "id": "E1",
        "title": "Q1 price trend: when does the clustered key provide the order for free?",
        "question": "What is one card's price history over 180 days?",
        "sql": None,
        "variants": [
            ("ORDER BY printing_name, price_date (joined column first)", Q1_JOINORDER),
            ("ORDER BY price_date only, one printing (clustered order)", Q1_CLUSTERED),
        ],
        "designs": [("baseline (PK only)", [])],
        "discussion": (
            "price_history is clustered on (printing_id, price_date), so within one "
            "printing the rows are already stored in date order. The question is when "
            "a query can actually USE that.\n\n"
            "Two shapes of the same user action are compared under the SAME physical "
            "design, so ordering is the only variable. The first sorts by "
            "printing_name -- a column of the JOINED table -- before price_date; no "
            "index on price_history can supply that order, so MySQL must sort. The "
            "second scopes to one printing and orders only by price_date, which is "
            "precisely the clustered key's own order, so the sort should disappear "
            "entirely.\n\n"
            "This experiment also records a negative result worth reporting: an "
            "earlier version of it tried to add INDEX(printing.card_id) as a second "
            "design. That index already exists -- InnoDB creates and maintains one on "
            "every foreign-key column to enforce the constraint -- so 'adding' it was "
            "a no-op that measured only noise, and it could not even be dropped "
            "afterwards (error 1553, needed in a foreign key constraint). The lesson "
            "is that the baseline already contains more indexes than the DDL appears "
            "to declare."
        ),
    },
    {
        "id": "E2",
        "title": "Q2 top movers: composite index column ORDER on the 2M-row table",
        "question": "Which cards moved most in the last 30 days?",
        "sql": Q2,
        "designs": [
            ("baseline (PK only)",                 []),
            ("+ INDEX(price_date)",                ["ph_date"]),
            ("+ INDEX(price_date, market_price)",  ["ph_date_market"]),
            ("+ INDEX(market_price, price_date)",  ["ph_market_date"]),
            ("+ both date and market first",       ["ph_date_market", "ph_market_date"]),
        ],
        "discussion": (
            "The central experiment. The clustered key begins with printing_id, which "
            "is the wrong leading column for a query that filters on a DATE across all "
            "printings, so the baseline must scan. Four alternatives then separate "
            "three distinct effects: (a) does an index on the filtered column help at "
            "all; (b) does adding market_price as a second column let the predicate "
            "market_price >= 1.00 be evaluated in the index, and does the index become "
            "covering, given that InnoDB appends the primary key (printing_id, "
            "price_date) to every secondary index; (c) does putting market_price FIRST "
            "ruin the plan, because the equality predicate on price_date then cannot "
            "use the leading column. With both indexes present, the last design shows "
            "which one the optimizer actually prefers when it is free to choose."
        ),
    },
    {
        "id": "E3",
        "title": "Q5 budget finder: at what selectivity does MySQL abandon the index?",
        "question": "Which cards can I afford within a budget, cheapest first?",
        "sql": None,                       # built per budget below
        "budgets": [0.25, 1.00, 5.00, 20.00, 100.00, 1000.00],
        "designs": [
            ("baseline (PK only)",                []),
            ("+ INDEX(price_date, market_price)", ["ph_date_market"]),
        ],
        "discussion": (
            "Prices are heavily skewed, so sweeping the budget from $0.25 to $1000 "
            "sweeps predicate selectivity from very low to nearly 100% WITHOUT "
            "changing the query shape or the available indexes. This isolates "
            "selectivity as the only variable and shows the crossover point where the "
            "optimizer decides that a range scan plus clustered-index lookups costs "
            "more than simply scanning the table. It is the project's direct evidence "
            "that plan choice is driven by estimated cost, not by query text."
        ),
    },
    {
        "id": "E4",
        "title": "Q4 artist leaderboard: a sort an index cannot provide",
        "question": "Which illustrators' cards are worth the most on average?",
        "sql": Q4,
        "designs": [
            ("baseline (PK only)",         []),
            ("+ INDEX(card.artist)",       ["card_artist"]),
            ("+ artist and date indexes",  ["card_artist", "ph_date_market"]),
        ],
        "discussion": (
            "ORDER BY AVG(market_price) sorts on a value that does not exist until "
            "aggregation is complete, so no index can supply the order: an explicit "
            "sort is unavoidable. Contrast with E1, where ORDER BY price_date is free. "
            "An index on card.artist can still help the GROUPING, so the experiment "
            "separates 'index helps the group-by' from 'index helps the order-by'. "
            "Sort buffer behaviour is recorded as well: if the grouped set exceeds "
            "sort_buffer_size MySQL spills to disk, which is the external-sort case "
            "from class."
        ),
    },
    {
        "id": "E5",
        "title": "Q3 five-table join: join order and algorithm across a 1k -> 2M size gap",
        "question": "Which Pokemon carry the most valuable cards?",
        "sql": Q3,
        "designs": [
            ("baseline (PK + FK indexes only)",   []),
            ("+ INDEX(price_date)",               ["ph_date"]),
            ("+ INDEX(price_date, market_price)", ["ph_date_market"]),
        ],
        "discussion": (
            "Relation sizes span pokemon (~1k), card_pokemon (~5.5k), card (~6.5k), "
            "printing (~12k) and price_history (~2.1M). Every join column except the "
            "date filter is already indexed -- the primary keys and the indexes "
            "InnoDB maintains for the foreign keys cover them -- so the only physical "
            "variable left is how the optimizer can reach the fact table. The "
            "interesting questions are which relation it drives the join from, "
            "whether it uses indexed nested-loop joins or builds hash joins, and "
            "whether giving it a date index changes the join order rather than just "
            "the access method."
        ),
    },
]


# ---------------------------------------------------------------------------
def baseline_indexes(cur):
    """Index names that belong to the baseline schema and must never be dropped."""
    cur.execute("""
        SELECT DISTINCT index_name, table_name
        FROM information_schema.statistics
        WHERE table_schema = DATABASE()""")
    return {(t, i) for i, t in cur.fetchall()}


def drop_experiment_indexes(cur, protected):
    """Remove every index this harness created, leaving the baseline intact.

    An index that InnoDB has bound to a foreign-key constraint cannot be
    dropped (error 1553). That is reported and skipped rather than raised: one
    stuck index must not abort the whole experiment run.
    """
    cur.execute("""
        SELECT DISTINCT table_name, index_name
        FROM information_schema.statistics
        WHERE table_schema = DATABASE() AND index_name LIKE 'idx\\_%%'""")
    stuck = []
    for tbl, idx in cur.fetchall():
        if (tbl, idx) in protected:
            continue
        try:
            cur.execute(f"DROP INDEX {idx} ON {tbl}")
        except Exception as e:
            if "1553" in str(e) or "foreign key" in str(e).lower():
                stuck.append((tbl, idx))
            else:
                raise
    if stuck:
        print(f"    [warn] could not drop {stuck} - bound to a foreign key. "
              f"Run sql/99_repair_stuck_index.sql to remove it.")
    return stuck


def set_params(cur):
    cur.execute("SET @as_of = (SELECT MAX(price_date) FROM price_history)")
    cur.execute("SET @d_then = @as_of - INTERVAL 30 DAY")


def current_indexes(cur, table="price_history"):
    cur.execute("""
        SELECT index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index)
        FROM information_schema.statistics
        WHERE table_schema = DATABASE() AND table_name = %s
        GROUP BY index_name ORDER BY index_name""", (table,))
    return [f"{n}({c})" for n, c in cur.fetchall()]


def time_query(cur, sql, runs):
    set_params(cur)
    cur.execute(sql); cur.fetchall()                    # warm-up, discarded
    times = []
    for _ in range(runs):
        set_params(cur)
        t0 = time.perf_counter()
        cur.execute(sql)
        rows = cur.fetchall()
        times.append((time.perf_counter() - t0) * 1000.0)
    return statistics.median(times), min(times), max(times), len(rows)


def plan_tree(cur, sql):
    set_params(cur)
    cur.execute("EXPLAIN FORMAT=TREE " + sql)
    return "\n".join(str(r[0]) for r in cur.fetchall())


def plan_analyze(cur, sql):
    set_params(cur)
    cur.execute("EXPLAIN ANALYZE " + sql)
    return "\n".join(str(r[0]) for r in cur.fetchall())


def plan_classic(cur, sql):
    set_params(cur)
    cur.execute("EXPLAIN " + sql)
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchall()


def rows_examined(cur, sql):
    """Handler counters are the honest 'how much did it actually touch' measure."""
    set_params(cur)
    cur.execute("FLUSH STATUS")
    cur.execute(sql); cur.fetchall()
    cur.execute("""SHOW SESSION STATUS WHERE Variable_name IN
                   ('Handler_read_rnd_next','Handler_read_next','Handler_read_key',
                    'Handler_read_first','Sort_scan','Sort_rows','Sort_merge_passes',
                    'Created_tmp_disk_tables','Created_tmp_tables')""")
    return {k: int(v) for k, v in cur.fetchall()}


def summarise_plan(tree, analyze):
    """Pull the few facts the report tables need out of the plan text."""
    blob = (tree or "") + "\n" + (analyze or "")
    return {
        "table_scan":  bool(re.search(r"Table scan on (a|b|ph|price_history)", blob)),
        "index_used":  bool(re.search(r"(Index (range )?scan|Index lookup|covering index)", blob, re.I)),
        "covering":    "covering index" in blob.lower(),
        "sort":        bool(re.search(r"\bSort\b", blob)),
        "hash_join":   "hash join" in blob.lower(),
        "nested_loop": "nested loop" in blob.lower(),
    }


def run_pair(cur, exp_id, design_name, sql, runs, protected, idx_keys, fh_summary, csv_rows,
             extra_label=""):
    drop_experiment_indexes(cur, protected)
    for k in idx_keys:
        cur.execute(IDX[k])
    cur.execute("ANALYZE TABLE price_history, printing, card, card_set, pokemon, card_pokemon")
    cur.fetchall()

    tree    = plan_tree(cur, sql)
    analyze = plan_analyze(cur, sql)
    cols, classic = plan_classic(cur, sql)
    med, lo, hi, nrows = time_query(cur, sql, runs)
    handlers = rows_examined(cur, sql)
    facts = summarise_plan(tree, analyze)
    idxs = current_indexes(cur)

    label = f"{exp_id}{extra_label}__{re.sub(r'[^A-Za-z0-9]+', '_', design_name).strip('_')}"
    with open(os.path.join(RAWD, label + ".txt"), "w", encoding="utf-8") as f:
        f.write(f"EXPERIMENT {exp_id}{extra_label}\nDESIGN: {design_name}\n")
        f.write(f"indexes on price_history: {idxs}\n")
        f.write(f"\nrows returned: {nrows}\n")
        f.write(f"median {med:.1f} ms  (min {lo:.1f}, max {hi:.1f}, n={runs})\n")
        f.write(f"handler counters: {handlers}\n")
        f.write("\n--- EXPLAIN (classic) ---\n")
        f.write(" | ".join(cols) + "\n")
        for r in classic:
            f.write(" | ".join("NULL" if v is None else str(v) for v in r) + "\n")
        f.write("\n--- EXPLAIN FORMAT=TREE ---\n" + tree)
        f.write("\n\n--- EXPLAIN ANALYZE ---\n" + analyze + "\n")

    print(f"    {design_name:<42} {med:>9.1f} ms   rows={nrows:<5} "
          f"scan={'Y' if facts['table_scan'] else 'n'} "
          f"idx={'Y' if facts['index_used'] else 'n'} "
          f"cover={'Y' if facts['covering'] else 'n'} "
          f"sort={'Y' if facts['sort'] else 'n'}")

    fh_summary.append(dict(design=design_name, median_ms=med, min_ms=lo, max_ms=hi,
                           rows=nrows, **facts,
                           handler_rnd_next=handlers.get("Handler_read_rnd_next", 0),
                           handler_read_next=handlers.get("Handler_read_next", 0),
                           sort_rows=handlers.get("Sort_rows", 0),
                           tmp_disk=handlers.get("Created_tmp_disk_tables", 0)))
    csv_rows.append(dict(experiment=exp_id + extra_label, design=design_name,
                         median_ms=round(med, 2), rows=nrows, **facts,
                         handler_rnd_next=handlers.get("Handler_read_rnd_next", 0),
                         sort_rows=handlers.get("Sort_rows", 0),
                         tmp_disk=handlers.get("Created_tmp_disk_tables", 0)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5, help="timed runs per design (median reported)")
    ap.add_argument("--only", default=None, help="run one experiment, e.g. E2")
    args = ap.parse_args()

    os.makedirs(RAWD, exist_ok=True)
    conn = db.connect()
    md, csv_rows = [], []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM price_history")
            total = cur.fetchone()[0]
            if total == 0:
                sys.exit("price_history is empty - run src/06_load_mysql.py first")
            cur.execute("SELECT MIN(price_date), MAX(price_date), "
                        "COUNT(DISTINCT price_date) FROM price_history")
            dmin, dmax, ndates = cur.fetchone()
            cur.execute("SELECT VERSION()")
            ver = cur.fetchone()[0]
            cur.execute("SELECT @@innodb_buffer_pool_size, @@sort_buffer_size")
            bp, sb = cur.fetchone()

            print(f"MySQL {ver} | price_history {total:,} rows | {ndates} dates "
                  f"{dmin}..{dmax}")
            print(f"buffer pool {int(bp)/1e6:.0f} MB | sort buffer {int(sb)/1e3:.0f} KB\n")

            md.append("# Physical-design experiments\n")
            md.append(f"MySQL `{ver}` - price_history **{total:,} rows** over {ndates} "
                      f"dates ({dmin} to {dmax}) - innodb_buffer_pool_size "
                      f"{int(bp)/1e6:.0f} MB, sort_buffer_size {int(sb)/1e3:.0f} KB\n")
            md.append("All timings are the **median of "
                      f"{args.runs} warm-cache runs** after a discarded warm-up. "
                      "InnoDB's buffer pool cannot be flushed without restarting the "
                      "server, so wall-clock time understates indexes whose benefit is "
                      "saved physical I/O; plan-level evidence (access method, rows "
                      "touched via handler counters, presence of a sort) is reported "
                      "alongside.\n")

            # The baseline must be the SCHEMA baseline. If the production
            # indexes from sql/02_indexes_production.sql have been applied,
            # they would be treated as part of the baseline and never dropped,
            # so every "before" measurement would silently include them.
            cur.execute("""
                SELECT DISTINCT index_name FROM information_schema.statistics
                WHERE table_schema = DATABASE() AND index_name LIKE 'idx\\_%%'""")
            contaminated = [r[0] for r in cur.fetchall()]
            if contaminated:
                sys.exit(
                    f"[abort] these tuning indexes are already present: "
                    f"{contaminated}\n"
                    f"        They would be mistaken for the baseline, so every "
                    f"'before' measurement\n"
                    f"        would include them and the comparisons would be "
                    f"meaningless.\n\n"
                    f"        Drop them first, e.g.:\n"
                    f"          mysql -u <user> -p pokemon_tcg "
                    f"-e \"DROP INDEX idx_ph_date_market ON price_history\"\n\n"
                    f"        Re-apply sql/02_indexes_production.sql after the "
                    f"experiments finish.")

            protected = baseline_indexes(cur)
            print(f"[baseline] protecting {len(protected)} schema indexes from dropping\n")

            for exp in EXPERIMENTS:
                if args.only and exp["id"] != args.only:
                    continue
                print(f"{exp['id']}  {exp['title']}")
                md.append(f"\n## {exp['id']} - {exp['title']}\n")
                md.append(f"**Application question:** {exp['question']}\n")
                md.append(f"{exp['discussion']}\n")
                rows = []

                if exp.get("variants"):
                    for design_name, keys in exp["designs"]:
                        for vlabel, vsql in exp["variants"]:
                            run_pair(cur, exp["id"], vlabel, vsql, args.runs,
                                     protected, keys, rows, csv_rows)
                elif exp.get("budgets"):
                    for design_name, keys in exp["designs"]:
                        for b in exp["budgets"]:
                            sql = exp_sql = Q5.format(budget=b)
                            print(f"  budget ${b}")
                            run_pair(cur, exp["id"], f"{design_name} @ budget ${b}",
                                     exp_sql, args.runs, protected, keys, rows, csv_rows,
                                     extra_label=f"_b{str(b).replace('.', '_')}")
                else:
                    for design_name, keys in exp["designs"]:
                        run_pair(cur, exp["id"], design_name, exp["sql"], args.runs,
                                 protected, keys, rows, csv_rows)

                md.append("| physical design | median ms | rows out | full scan | "
                          "index used | covering | sort | rows touched | sorted rows | tmp on disk |")
                md.append("|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|")
                for r in rows:
                    md.append(f"| {r['design']} | {r['median_ms']:.1f} | {r['rows']} | "
                              f"{'yes' if r['table_scan'] else 'no'} | "
                              f"{'yes' if r['index_used'] else 'no'} | "
                              f"{'yes' if r['covering'] else 'no'} | "
                              f"{'yes' if r['sort'] else 'no'} | "
                              f"{r['handler_rnd_next'] + r['handler_read_next']:,} | "
                              f"{r['sort_rows']:,} | {r['tmp_disk']} |")
                md.append("")
                print()

            drop_experiment_indexes(cur, protected)
            print("[cleanup] experiment indexes dropped; schema back to baseline")
    finally:
        conn.close()

    with open(os.path.join(RES, "experiments_summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    if csv_rows:
        with open(os.path.join(RES, "experiments_summary.csv"), "w", newline="",
                  encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
            w.writeheader(); w.writerows(csv_rows)
    print(f"\n[done] results/experiments_summary.md  (+ .csv, + raw plans in "
          f"results/experiments/)")


if __name__ == "__main__":
    main()
