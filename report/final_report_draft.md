# Pokémon TCG Price Tracker
## A MySQL study in database design, physical design and query processing

**DSCI 551 — Foundations of Data Management, Fall 2026**
**Zike Zeng — individual project**

> **DRAFT.** Every `<<MEASURE: ...>>` marker is a number that must be filled in
> from `results/` output. Nothing is to be guessed: if a run has not produced
> the figure, the marker stays until it has.

---

## A. Introduction

### Problem

Online marketplaces price Pokémon cards one listing at a time. A collector can
look up what a single card costs, but cannot ask questions that cut across the
catalogue: which cards are rising fastest, which sets are holding their value,
which Pokémon or which illustrators command the highest prices, or whether
paying to have a card professionally graded returns more than it costs.

Those questions are not hard to express — they are joins, aggregations and
rankings over a few months of daily prices. They are hard to *answer* because
no marketplace exposes the data in a form that supports them.

### Motivation

I collect Pokémon cards, so the questions are ones I actually have. For this
course the domain has a second, more useful property: it produces a genuinely
large and skewed fact table from free public sources. Daily prices for every
printing of every modern card give roughly two million rows, and card prices
span four orders of magnitude — most printings are worth cents while a few
chase cards run into the hundreds of dollars. That skew is what makes
selectivity, index choice and plan selection *measurable* rather than
theoretical.

### Application goals

1. Load real daily price history for English cards released since October 2021.
2. Model sets, cards, printings, prices, species and graded sales relationally.
3. Answer six concrete collector questions in SQL.
4. Use that workload to study how MySQL executes the queries, and how physical
   design changes what it does.

The emphasis, per the course guidelines, is on items 2–4 rather than on the
interface.

---

## B. Data

### B.1 Sources

| Source | Provides | Access | Volume |
|---|---|---|---|
| **TCGCSV price archive** (`tcgcsv.com/archive/tcgplayer/`) | daily TCGplayer prices per product and printing: low / mid / high / market / direct-low | free, no key; immutable daily `.7z` archives from 2024-02-08 | ~44,600 Pokémon rows/day × 180 days ≈ **8.0M rows** |
| **Pokémon TCG API open data** (`github.com/PokemonTCG/pokemon-tcg-data`, MIT) | sets, cards, rarity, printed number, illustrator, national Pokédex numbers | free, no key | 42 sets, **6,527 cards** |
| **PokéAPI** (`pokeapi.co`) | species name, types, generation | free, no key; cached locally per its fair-use policy | **<<MEASURE: species count from data/raw/pokemon.csv>>** |
| **PokemonPriceTracker** (`/api/v2/cards`) | graded (PSA/CGC/BGS/SGC) sale prices from eBay | free tier: 100 credits/day, 3 days history | **<<MEASURE: graded rows and cards covered>>** |

### B.2 Deviation from the proposal, and why

The proposal named **PokemonPriceTracker** as the source of the price history.
In implementation its free tier proved unusable for that purpose: it caps price
history at **three days** and 100 credits per day, and each card costs 1–3
credits with history costing one more. That yields on the order of fifty cards
and a few hundred price rows per day — three to four orders of magnitude short
of what any index or plan analysis needs.

The price history therefore moved to the **TCGCSV daily archive**, which
mirrors the same upstream data (TCGplayer's pricing API) and publishes an
immutable archive for every day since 8 February 2024, free and without a key.
PokemonPriceTracker is still used, inside its free limits, for the one thing
TCGplayer does not publish: **graded** sale prices.

Two schema consequences follow directly, and both are visible in
`sql/01_schema.sql`:

* The TCGplayer daily feed carries **no per-condition price** and **no sales
  volume**. The proposal's `price_history(printing_id, card_condition,
  price_date, market_price, volume)` therefore becomes
  `price_history(printing_id, price_date, low/mid/high/market/direct_low)`.
  The key is cleaner and the table narrower, but per-condition questions are
  out of reach with this source.
* `graded_sale` covers only the highest-value cards rather than the catalogue,
  so every figure in Q6 is conditional on that subset. This is stated wherever
  Q6 results appear rather than implied away.

### B.3 Acquisition process

The pipeline is nine numbered scripts in `src/`, each idempotent and re-runnable
(`README.md` §3 gives the exact commands).

```
01 download_prices      TCGCSV daily .7z archives -> one CSV per day (Pokémon only)
02 fetch_tcgcsv_catalog TCGplayer groups + card products (the price-side identity)
03 fetch_pokeapi        species attributes, cached locally
04 build_catalog        sets / cards / card-species links from the open data set
05 match_and_build      integrate the two sides; emit load files + match report
06 load_mysql           create schema from DDL, bulk load
08 fetch_graded         graded prices for the top-value cards (free-tier limited)
09 load_graded
07 run_experiments      the physical-design experiments (Section F)
```

Two acquisition details are worth recording. First, the archive provider
explicitly asks that archives not be re-downloaded, since they are immutable
and bandwidth is its cost; step 01 therefore skips any date already on disk and
spaces requests. Second, an early version of step 01 downloaded 20 archives
successfully and failed to extract every one of them, because the installed
`py7zr` version has no `SevenZipFile.read()`. It wasted bandwidth silently. The
fix was both a working extraction path and a **guard**: the script now aborts
if the first date fails, and after three consecutive failures. *A pipeline that
fails loudly on the first item is worth more than one that retries 180 times.*

### B.4 Integrating two sources with no shared identifier

This was the hardest part of the data work and the source of the most
instructive bugs.

The two sides name the same things differently and share no key:

| | catalogue side | price side (TCGplayer) |
|---|---|---|
| set | `set_id = 'sv3pt5'`, name `151` | `groupId = 23237`, name `SV: Scarlet & Violet 151` |
| card | `card_id = 'sv3pt5-6'`, number `6`, name `Charizard ex` | `productId = 517724`, number `006/165`, name `Charizard ex - 006/165` |

So sets are matched by **name**, and cards by **(set, printed number)** with the
**card name as a tie-breaker**. Three problems surfaced, each fixed differently:

1. **Accent loss.** `Pokémon GO` normalised to `pokmongo` because non-ASCII
   characters were being deleted, and so failed to match TCGplayer's
   `Pokemon GO`. Fixed properly, by folding accents to ASCII
   (`unicodedata.normalize("NFKD")`) rather than dropping them.

2. **Over-aggressive prefix stripping — the dangerous one.** TCGplayer prefixes
   most group names with a set code (`SWSH12: Silver Tempest`), so an early
   version stripped everything before the first `": "`. That collapsed
   `Celebrations: Classic Collection` and `30th Celebration: Classic
   Collection` onto the same string `classiccollection`, assigning **two
   different sets to one TCGplayer group**. This would not have raised an
   error; it would have silently attached one set's prices to another set's
   cards. Fixed by matching on the full name first and stripping only a prefix
   that *looks like a set code*, plus an explicit check that no group is
   claimed by more than one set.

3. **Genuine naming differences.** Four sets differ across sources in ways no
   rule should paper over — `151` vs `SV: Scarlet & Violet 151`,
   `Scarlet & Violet` vs `SV01: Scarlet & Violet Base Set`,
   `Scarlet & Violet Black Star Promos` vs `SV: Scarlet & Violet Promo Cards`,
   `McDonald's Collection 2022` vs `McDonald's Promos 2022`. These are recorded
   as four explicit mappings in `config/set_group_overrides.json` and verified
   against release dates. Encoding four known facts is honest; inventing a
   fuzzy rule to "discover" them would not be.

**Outcome** (from `results/05_match_report.txt`):

| | |
|---|---|
| sets mapped to a TCGplayer group | **42 / 42** |
| groups claimed by more than one set | **0** |
| in-scope products matched to a card | **<<MEASURE>>** (≈94.8% in pre-run validation) |
| catalogue cards that can carry a price | **<<MEASURE>>** (≈99.8%, 6,516 / 6,527) |
| matched only via the card-name tie-break | **<<MEASURE>>** (12 in validation) |
| unmatched products | **<<MEASURE>>** (81, all `svp` promos) |
| excluded by design: `Code Card` products | **<<MEASURE>>** (596) |

The unmatched products are not a defect to hide: they are Scarlet & Violet
Black Star Promos that TCGplayer lists but the catalogue has not yet recorded.
Unmatched printings are loaded with `card_id` NULL so that coverage stays
*measurable* rather than silently dropped.

### B.5 Data quality found in the catalogue

Measured, not assumed, and each one changes a decision downstream:

| Finding | Count | Consequence |
|---|---|---|
| cards with no illustrator | 1,437 of 6,527 | Q4 must exclude them and say so; an artist leaderboard over unattributed cards is wrong |
| cards with no national Pokédex number | 1,055 | Trainer and Energy cards; Q3 joins through `card_pokemon` and correctly excludes them |
| cards with no rarity | 15 | nullable column; rarity filters must tolerate NULL |
| `(set_id, number)` duplicate keys | 4 sets affected, 9 cards | `card_id` must stay the primary key; the product matcher needs the name tie-break |
| cards depicting more than one species | **0** | the source models this as an array (M:N) but in this scope it is 1:0..1 — see §C.4 |
| `Code Card` products | 596 | online redemption codes, not collectible cards; excluded |

### B.6 Final database size

**<<MEASURE: paste the information_schema table from step 06 — rows, data MB,
index MB per table, and the total>>**

| table | rows | data MB | index MB |
|---|---:|---:|---:|
| price_history | | | |
| printing | | | |
| card | | | |
| card_pokemon | | | |
| card_set | | | |
| pokemon | | | |
| graded_sale | | | |

Note for the discussion: how much of the total is **index** rather than data,
and how that grows in Section F when experiment indexes are added to the 2M-row
table.

---

## C. Database design

### C.1 ER model

```
card_set ──1:N──> card ──1:N──> printing ──1:N──> price_history
                   │                                   
                   ├──1:N──> graded_sale
                   │
                   └──N:M──> card_pokemon <──N:1── pokemon
```

**<<INSERT: ER diagram image>>**

### C.2 Relational schema

Seven tables; full DDL with inline rationale in `sql/01_schema.sql`.

| table | key | notes |
|---|---|---|
| `card_set` | `set_id` | `tcg_group_id` UNIQUE, nullable — the 1:1 bridge to TCGplayer |
| `card` | `card_id` | FK → `card_set`; `supertype` is an `ENUM` of 3 values |
| `pokemon` | `dex_number` | from PokéAPI |
| `card_pokemon` | `(card_id, dex_number)` | junction; see §C.4 |
| `printing` | `printing_id` (surrogate) | `(product_id, printing_name)` UNIQUE natural key; `card_id` nullable |
| `price_history` | `(printing_id, price_date)` | the large table; see §C.5 and §E |
| `graded_sale` | `(card_id, grader, grade, sale_date)` | `grade` is `DECIMAL(3,1)` — half grades exist |

### C.3 Data types chosen against the measured data

* `card.name` — longest observed 37 characters → `VARCHAR(64)`.
* `card.artist` — longest observed 91 → `VARCHAR(128)`, nullable.
* `card.number` — **`VARCHAR(16)`, never an integer.** It is a printed *label*:
  `6`, `TG05`, `SV001`, `006/165`. Arithmetic on it is meaningless, and
  normalising it is a *matching* problem, not a storage one.
* `card.supertype` — exactly three values (`Pokémon`, `Trainer`, `Energy`) →
  `ENUM`, one byte, and invalid values are rejected at insert time.
* prices — `DECIMAL(10,2)`, not `FLOAT`: money, and equality comparisons in
  queries must be exact.
* `price_date` — `DATE` (3 bytes), not `DATETIME`: the feed is daily.
* charset `utf8mb4` throughout — `Pokémon` carries an accent.

### C.4 Design decision: keeping `card_pokemon`

The Pokémon TCG API models `nationalPokedexNumbers` as an **array**, so a card
may depict several species — older TAG TEAM cards such as *Pikachu & Zekrom GX*
do. I measured this across the project's 42 sets: **no card references more
than one species.** In this scope the relationship is 1:0..1, not M:N.

The junction table is kept anyway, for three reasons:

1. it stays faithful to the source's cardinality;
2. it remains correct if the scope widens to older sets, with no migration;
3. 1,055 cards (Trainer, Energy) depict **no** species, which a nullable
   `card.dex_number` would model less cleanly than simply having no row.

The proposal described this as M:N. The honest statement is the one above: the
source permits M:N, the data in scope does not exercise it.

### C.5 Design decision: the surrogate `printing_id`

`(product_id, printing_name)` is the natural key — the price feed identifies
every row by exactly that pair — and it is declared `UNIQUE`. But the **primary
key** is a 4-byte surrogate `printing_id`, and that is a *physical* decision,
not a modelling preference.

`price_history` has ~2M rows and is clustered on a key beginning with the
printing reference. InnoDB also appends the primary key of a table to every
secondary index on it. Using the natural key would therefore put
`INT + VARCHAR(32)` — up to 36 bytes — into every one of two million rows *and*
into every secondary index built on that table in Section F, instead of four
bytes. Section F reports the index sizes that result.

---

## D. Query workload

Six application questions, in `sql/queries/`. Each file states the question
before any SQL. Q1-Q5 are implemented, measured and exposed in the interface;
Q6 is modelled and written but its table is unpopulated, for the reason given
in the Limitations.

| | Application question | Operations exercised |
|---|---|---|
| **Q1** | What is this card worth now, and how has it moved over 30/90/180 days? | equality + range filter, 2–3 joins, index-provided ordering |
| **Q2** | Which cards and sets gained or lost most this period? | self-join on two dates, 3 further joins, computed %, ORDER BY … LIMIT, GROUP BY roll-up |
| **Q3** | Which Pokémon carry the most valuable cards? | 5-table join across both sources, aggregation, GROUP BY, HAVING |
| **Q4** | Which illustrators' cards are worth most? | GROUP BY a 288-value column, ORDER BY an **aggregate** |
| **Q5** | What can I afford within a budget? | range predicate with tunable selectivity, ORDER BY … LIMIT |
| **Q6** | Is grading a card worth it? | join across two independently sourced fact tables — **designed, not populated; see Limitations** |

**<<MEASURE: for each query, paste result row counts and a representative
result sample. Do this after loading, so the report shows real output.>>**

---

## E. Physical database design

### E.1 The baseline is deliberately bare

`sql/01_schema.sql` creates **only** primary keys and the indexes InnoDB
requires to enforce foreign keys. No tuning index is in the DDL. Every
performance index in this project is created by `src/07_run_experiments.py`,
one design at a time, so each experiment has an honest "before" measurement.

One consequence is worth naming: `price_history` has a foreign key on
`printing_id` but **no separate index for it**, because `printing_id` is the
leftmost column of the primary key and the clustered index already satisfies
InnoDB's requirement. A naive design adds a redundant index here.

### E.2 The central trade-off: which column leads the clustered key

InnoDB clusters a table on its primary key, so the choice of
`PRIMARY KEY (printing_id, price_date)` is a *storage layout* decision:

* **printing first** — all ~180 daily rows for one printing are physically
  adjacent. Q1, the most frequent action in the application ("show me this
  card's history"), becomes one contiguous range scan, already ordered by date,
  with no secondary lookup and no sort.
* **the cost** — a query that filters on a *date* across all printings (Q2, Q5)
  has no useful leading column and must scan.

That is a real trade-off, not an oversight, and Section F measures both sides of
it rather than asserting one.

### E.3 Indexes considered

| index | intended to serve | hypothesis |
|---|---|---|
| `(price_date)` | Q2, Q5 date filter | should turn the scan into a range scan; InnoDB appends the PK so it also carries `printing_id` |
| `(price_date, market_price)` | Q2, Q5 | lets `market_price >= 1.00` be evaluated **in the index**; potentially covering |
| `(market_price, price_date)` | — | deliberate control: wrong leading column for an equality on date |
| `(price_date, market_price, printing_id)` | Q2 | explicitly covering; tests whether it beats the implicit PK suffix |
| `printing(card_id)` | Q1, Q3, Q5 | find a card's printings without scanning `printing` |
| `card(artist)` | Q4 | help the grouping, which no index can help the *ordering* of |

### E.4 Indexes implemented

**<<MEASURE: after the experiments, state which indexes are worth keeping
permanently and why, with the evidence from Section F. Include their size on
disk and the write cost of maintaining them on the 2M-row table.>>**

---

## F. Query-processing and performance analysis

> This is the most important section of the report. All raw plans are in
> `results/experiments/`; the comparison tables are generated into
> `results/experiments_summary.md` by `src/07_run_experiments.py`.

### F.0 Measurement method, and its limits

Each (query, physical design) pair is measured as: build the design, `ANALYZE
TABLE`, capture `EXPLAIN FORMAT=TREE` and `EXPLAIN ANALYZE`, then time the
query — one warm-up run discarded, median of five. Rows actually touched are
read from MySQL's handler counters (`Handler_read_rnd_next`,
`Handler_read_next`), and sort behaviour from `Sort_rows`,
`Sort_merge_passes` and `Created_tmp_disk_tables`.

**The honest limitation:** InnoDB's buffer pool cannot be flushed without
restarting the server, so these are **warm-cache** measurements. That
*understates* indexes whose benefit is saved physical I/O. Plan-level evidence
— access method, rows touched, presence of a sort — is therefore reported
alongside wall-clock time rather than relying on timing alone.

Environment: **<<MEASURE: MySQL version, innodb_buffer_pool_size,
sort_buffer_size, row count, date range>>**

### F.1 E1 — Does the clustered key already serve Q1?

**Question:** one card's price history over 180 days.
**Designs:** baseline → `+ INDEX(printing.card_id)`.

**<<MEASURE: paste the E1 table>>**

Expected finding, to be confirmed or corrected against the run: the fact table
needs no new index, and the only available win is on the *small* side —
locating the card's printings without scanning `printing`. Discuss: this is the
case where the right answer is "index the small table, not the big one".

### F.2 E2 — Composite index column order on the 2M-row table

**Question:** which cards moved most in the last 30 days (Q2).
**Designs:** baseline → `(price_date)` → `(price_date, market_price)` →
`(market_price, price_date)` → both.

**<<MEASURE: paste the E2 table>>**

Points to make, each tied to a specific row of that table:

* why the baseline must scan: the clustered key leads with `printing_id`;
* what `(price_date)` changes, and that InnoDB's appending of the PK means it
  already carries `printing_id` for the self-join;
* whether `(price_date, market_price)` lets the `>= 1.00` predicate be
  evaluated in the index, and whether the plan reports a covering index;
* why `(market_price, price_date)` is the wrong shape — an equality predicate
  on `price_date` cannot use a non-leading column — and what the plan does
  instead;
* with both present, which one the optimizer chooses, and what that says about
  its cost model;
* which join algorithm appears, and whether it changes between designs.

### F.3 E3 — Selectivity: where MySQL abandons the index

**Question:** what can I afford within a budget (Q5), budget swept
\$0.25 → \$1 → \$5 → \$20 → \$100 → \$1000, with the index held constant.

**<<MEASURE: paste the E3 table, and give the measured selectivity (fraction of
rows matching) at each budget — the Streamlit Budget tab reports this
directly>>**

This is the project's cleanest evidence that plan choice is **cost-based, not
text-based**: the query shape and the available indexes never change, only the
fraction of rows the predicate matches. Identify the crossover point and relate
it to the cost of random clustered-index lookups versus a sequential scan.

### F.4 E4 — A sort no index can provide, and external sorting

**Question:** which illustrators' cards are worth most (Q4).
**Designs:** baseline → `+ INDEX(card.artist)` → `+ artist and date indexes`.

**<<MEASURE: paste the E4 table, including Sort_rows, Sort_merge_passes and
Created_tmp_disk_tables>>**

The contrast with E1 is the point: `ORDER BY price_date` in Q1 is free because
the clustered index stores rows in that order, while `ORDER BY
AVG(market_price)` here **cannot** be served by any index — the sort key does
not exist until aggregation completes. Separate "index helps the GROUP BY" from
"index helps the ORDER BY". If the grouped set exceeds `sort_buffer_size`,
report the spill to disk and connect it to external merge sort from class.

### F.5 E5 — Join order and algorithm across a 1k → 2M size gap

**Question:** which Pokémon carry the most valuable cards (Q3).
**Designs:** baseline → `+ INDEX(printing.card_id)` → `+ that and a date index`.

**<<MEASURE: paste the E5 table and the chosen join orders from the TREE
plans>>**

Discuss: which relation the optimizer drives the join from; whether it uses
indexed nested-loop joins or builds hash joins; which algorithms *could*
implement each join in principle, and how that compares with what MySQL
actually chose. Relation cardinalities: `pokemon` ≈ 1k, `card_pokemon` ≈ 5.5k,
`card` ≈ 6.5k, `printing` ≈ 12k, `price_history` ≈ 2M.

---

## G. NoSQL component

Not included. The course guidelines make NoSQL optional for a one-person
project and allow deeper MySQL physical-design analysis in its place. That is
where the effort went: five experiments covering index selection, composite
column order, selectivity sweeps, sort behaviour and join order, rather than a
thin reimplementation of part of the schema in MongoDB.

---

## H. Findings and lessons learned

### Database-design findings

* **The clustered key is the single highest-leverage decision.** Choosing
  `(printing_id, price_date)` made the most frequent query free and the
  cross-sectional queries expensive. No secondary index recovers what the
  clustering choice gives away; it only mitigates it.
* **A surrogate key can be a physical optimisation.** `printing_id` exists to
  keep 4 bytes rather than up to 36 in two million rows and in every secondary
  index on them.
* **Model what the data does, not what the source permits.** `card_pokemon`
  measured as 1:0..1 even though the API's array implies M:N. Saying so, and
  justifying keeping the table anyway, is stronger than repeating the proposal.
* **A foreign key does not always need its own index** — not when its column
  leads the primary key.

### Performance findings

**<<MEASURE: fill from Section F. Include at least one result that contradicted
the hypothesis in §E.3 — those are the findings worth reporting.>>**

### Unexpected optimizer behaviour

**<<MEASURE: e.g. an available index MySQL declined to use, and the selectivity
at which it changed its mind>>**

### Data-engineering lessons

* **Silent integration bugs are the dangerous ones.** The colon-stripping bug
  would have attached one set's prices to another set's cards without a single
  error. The fix that matters is not the better matcher — it is the *assertion*
  that no TCGplayer group is claimed by two sets.
* **Fail on the first item, not the hundredth.** Twenty archives downloaded and
  all twenty discarded, because extraction was broken. The guard added
  afterwards (abort if the first date fails) is now the most valuable four
  lines in the pipeline.
* **Measure the data before choosing types and joins.** Every type width, and
  the LEFT-versus-INNER decision in Q3 and Q4, came from counting nulls and
  duplicates first.
* **Verify a free API's real limits before designing around it.** The
  proposal's entire fact table rested on a tier that returns three days of
  history.

### Limitations

* No per-condition prices and no sales volume — the daily feed publishes
  neither. Both were in the proposal and had to be dropped.
* `graded_sale` covers only top-value cards (free-tier credits), so Q6's
  conclusions are conditional on that subset.
* TCGplayer USD only; Cardmarket (EUR) not included.
* Warm-cache timings (§F.0).
* 180 days of history, so "180-day movement" uses the full window and cannot be
  compared across windows.

### Possible improvements

* Widen scope to older sets, which would both grow `price_history` and actually
  exercise the M:N `card_pokemon` relationship.
* Partition `price_history` by date range and compare partition pruning against
  the secondary-index designs in E2.
* Measure cold-cache performance by restarting the server between runs, to
  separate saved I/O from saved CPU.
* A materialised daily summary table for Q2/Q4, and compare its maintenance
  cost against the query cost it removes.

---

## I. Team contributions

Individual project. All work — data acquisition, source integration, schema
design, loading, query workload, physical-design experiments, interface and
report — by Zike Zeng.

---

## J. Code and reproducibility

**<<INSERT: shareable Google Drive link>>**

The repository contains `README.md` (sources, full reproduction commands,
schema overview, experiment summary, limitations), the numbered pipeline in
`src/`, DDL and queries in `sql/`, the interface in `app/`, and all generated
evidence in `results/` — the match report, the experiment summary tables, and
the raw `EXPLAIN` / `EXPLAIN ANALYZE` output for every (query, design) pair.

Not included in the upload: `config/db.ini` (local credentials) and the
downloaded raw data under `data/`, which any reader can regenerate with the
commands in `README.md` §3.
