# Pokémon TCG Price Tracker

DSCI 551 — Foundations of Data Management, Fall 2026
Course project (individual) — **Zike Zeng**

A MySQL database that tracks the market value of English Pokémon TCG cards
released from October 2021 onward, built to study database design, physical
design and query processing on a real, million-row dataset.

---

## 1. What this is

Marketplaces show prices one card at a time. A collector cannot easily ask
cross-cutting questions: which cards are rising, which sets hold value, which
Pokémon or illustrators command the highest prices, or whether paying to grade
a card pays off. This project loads real daily price history into a relational
schema so those questions become SQL, then uses that workload to study how
MySQL actually executes them.

## 2. Data sources

| Source | What it provides | Access | Volume |
|---|---|---|---|
| **TCGCSV** price archive (`tcgcsv.com/archive/tcgplayer/`) | daily TCGplayer prices per product and printing: low / mid / high / market / direct-low | free, no key; immutable daily `.7z` archives from 2024-02-08 | ~44,600 Pokémon rows/day × 180 days ≈ **8.0M rows downloaded** |
| **Pokémon TCG API data** (`github.com/PokemonTCG/pokemon-tcg-data`, MIT) | sets, cards, rarity, printed number, artist, national Pokédex numbers | free, no key, one clone | 42 sets, **6,527 cards** |
| **PokéAPI** (`pokeapi.co`) | species name, types, generation | free, no key, cached locally per its fair-use policy | ~1,025 species |
| **PokemonPriceTracker** (`pokemonpricetracker.com/api/v2`) | graded (PSA/CGC/BGS/SGC) sale prices from eBay | free tier: 100 credits/day, 3 days history | top-value cards only — see limitation below |

After the project's scope filter (English sets released 2021-10-01 onward) the
8.0M downloaded price rows reduce to roughly **2M rows** in `price_history`.

### Deviations from the proposal, and why

The proposal named **PokemonPriceTracker** as the source of the price history.
Its free tier turns out to cap history at **3 days** and 100 credits/day
(~50 cards/day), which yields a few hundred price rows — far too little to
support any meaningful index or query-plan analysis. The price history was
therefore moved to the **TCGCSV daily archive**, which mirrors the same
upstream data (TCGplayer) and provides genuine per-day history back to
February 2024 at no cost.

Two consequences follow, both visible in the schema:

* The TCGplayer daily feed carries **no per-condition price** and **no sales
  volume**, so `price_history` drops `card_condition` and `volume`, and its
  key becomes `(printing_id, price_date)`.
* PokemonPriceTracker is still used, within its free limits, for the
  **graded** prices that TCGplayer does not publish. `graded_sale` therefore
  covers only the highest-value cards, and every result in Q6 is conditional
  on that subset.

## 3. Reproducing the database

Requirements: MySQL 8, Python 3.9+, and `pip install -r requirements.txt`.

```bash
cp config/db.example.ini config/db.ini      # then edit the password

python3 src/01_download_prices.py --probe   # verify one day works
python3 src/01_download_prices.py --days 180
python3 src/02_fetch_tcgcsv_catalog.py      # TCGplayer product identity
python3 src/03_fetch_pokeapi.py             # species attributes
python3 src/04_build_catalog.py             # sets / cards / card-species links
python3 src/05_match_and_build.py           # match the two sides, build load files
python3 src/06_load_mysql.py                # create schema + bulk load

export PPT_API_KEY=...                      # optional, for Q6
python3 src/08_fetch_graded.py --probe
python3 src/08_fetch_graded.py --limit 40
python3 src/09_load_graded.py
```

Every step is idempotent: `01` skips days already on disk, `06` rebuilds the
database from scratch, and the fetchers cache.

## 4. Schema

Seven tables — see `sql/01_schema.sql`, which documents each design decision
inline.

```
card_set ──1:N──> card ──1:N──> printing ──1:N──> price_history   (~2M rows)
                    │                                   
                    ├──1:N──> graded_sale
                    │
                    └──N:M──> card_pokemon <──N:1── pokemon
```

`sql/01_schema.sql` deliberately creates **only primary keys and foreign
keys**. Every performance index is added by `src/07_run_experiments.py`, one
design at a time, so each experiment has an honest "before" measurement.

## 5. Query workload

Six application questions, in `sql/queries/`. Each file states the real-world
question before any SQL.

| | Question | Exercises |
|---|---|---|
| Q1 | What is one card's price now, and over 30/90/180 days? | clustered range scan, index-provided ordering |
| Q2 | Which cards and sets moved most this period? | self-join on two dates, composite index column order |
| Q3 | Which Pokémon carry the most valuable cards? | 5-table join across both sources, join order |
| Q4 | Which illustrators' cards are worth most? | GROUP BY + ORDER BY an aggregate — unavoidable sort |
| Q5 | What can I afford within a budget? | range predicate, selectivity crossover |
| Q6 | Is grading a card worth it? | join across two independent fact tables — designed, not populated (see Limitations) |

## 6. Physical-design experiments

`python3 src/07_run_experiments.py` runs five experiments and writes
`results/experiments_summary.md` plus the raw `EXPLAIN` / `EXPLAIN ANALYZE`
output for every (query, design) pair.

| | Studies |
|---|---|
| E1 | Does the clustered key already serve a one-card range scan? (index the *small* table instead) |
| E2 | Composite index **column order** on the 2M-row table: none vs `(price_date)` vs `(price_date, market_price)` vs `(market_price, price_date)` vs both |
| E3 | **Selectivity**: sweep the budget $0.25 → $1000 on one index and find where MySQL abandons it |
| E4 | A sort **no index can provide**, and when it spills to disk (external sorting) |
| E5 | Join order and algorithm across relations spanning 1k → 2M rows |

Measurements are the median of warm-cache runs; InnoDB's buffer pool cannot be
flushed without a restart, so plan-level evidence (access method, handler
counters, presence of a sort) is reported alongside wall-clock time rather than
relying on timing alone.

## 7. Interface

```bash
streamlit run app/streamlit_app.py
```

Five screens, one per implemented query (Q1-Q5). Every figure is fetched from
MySQL at request time — nothing is hard-coded. Each screen has an **"SQL and execution plan"**
panel that shows the exact statement it ran and runs `EXPLAIN` or
`EXPLAIN ANALYZE` on it, so query processing can be demonstrated from the UI.

## 8. Limitations

* `graded_sale` is **designed but not populated**, so Q6 has no result and no
  interface screen. TCGplayer, the source of every other price here, publishes
  no graded prices; the only free alternative (PokemonPriceTracker) allows 100
  credits/day over a 3-day window, which covers a few dozen cards. A premium
  computed from that would describe an arbitrary handful of cards rather than
  grading economics, so it is declared rather than reported. The schema and
  `sql/queries/Q6_grading_premium.sql` document how the question would be
  answered.
* No per-condition prices or sales volume — the upstream daily feed has neither.
* Prices are USD TCGplayer only; Cardmarket (EUR) is not included.
* Timings are warm-cache (see §6).
* NoSQL is not included; as a solo project the additional depth went into the
  physical-design analysis instead, which the course guidelines allow.

## 9. Layout

```
src/        numbered pipeline steps, run in order
sql/        01_schema.sql, queries/, experiments/
app/        Streamlit interface
data/raw/        downloaded source data (gitignored)
data/processed/  CSVs ready to load (gitignored)
results/         match report, experiment output, raw query plans
report/          final report
config/          db.example.ini, set_group_overrides.json
```
