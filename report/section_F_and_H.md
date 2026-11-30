## F. Query-processing and performance analysis

> Raw plans for every (query, design) pair are in `results/experiments/` and
> `results/deepdive/`; the generated comparison tables are
> `results/experiments_summary.md` and `results/deepdive.md`.

### F.0 Method, and what it cannot show

Each (query, physical design) pair is measured as: build the design,
`ANALYZE TABLE`, capture `EXPLAIN FORMAT=TREE` and `EXPLAIN ANALYZE`, then time
the query — one warm-up run discarded, median of five (eleven where the
differences turned out to be small). Rows actually touched are read from
MySQL's handler counters, and sort behaviour from `Sort_rows`,
`Sort_merge_passes` and `Created_tmp_disk_tables`.

Environment: MySQL 8.4.13, `price_history` 2,145,792 rows over 180 dates with
12,313 printings priced on the latest date, `innodb_buffer_pool_size` 134 MB,
`sort_buffer_size` 256 KB.

**The limitation to state up front:** InnoDB's buffer pool cannot be flushed
without restarting the server, so these are warm-cache measurements. They
understate indexes whose benefit is saved physical I/O. Plan-level evidence —
access method, rows touched, presence of a sort — is therefore reported next to
every timing, and §F.5 shows a case where relying on timing alone would have
produced a false conclusion.

A second observation about the baseline deserves recording, because it caused a
failed experiment. The DDL declares seven primary keys and six foreign keys,
but InnoDB silently creates and maintains an index on every foreign-key column
to enforce the constraint. The baseline therefore already contains indexes on
`card(set_id)`, `card_pokemon(dex_number)`, `printing(card_id)` and
`graded_sale(card_id)` that the DDL never names. An early version of E1 tried to
"add" `INDEX(printing.card_id)` as a second design; it was a duplicate of the
existing foreign-key index, measured nothing but noise, and then could not be
dropped at all (error 1553, *needed in a foreign key constraint*), which aborted
the run. **The baseline contains more indexes than the schema appears to
declare**, and an experiment must be designed against the real baseline rather
than the written one.

---

### F.1 E1 — When does the clustered key provide the order for free?

`price_history` is clustered on `PRIMARY KEY (printing_id, price_date)`, so
within one printing the rows are physically stored in date order. The question
is when a query can actually exploit that. Two shapes of the *same* user action
were run under the *same* physical design, so ordering is the only variable.

| query shape | median | rows out | access method | `Sort_rows` | `Sort_scan` |
|---|---:|---:|---|---:|---:|
| `ORDER BY printing_name, price_date` (joined column first) | 3.6 ms | 180 | PK lookups | **180** | 1 |
| `ORDER BY price_date`, one printing (clustered order) | 3.4 ms | 180 | `Index range scan on ph using PRIMARY over (printing_id = 4277 AND '2026-06-01' <= price_date)` | **0** | 0 |

The second plan contains **no sort operator at all**, and `Sort_rows` is exactly
zero: the 180 rows are returned in the order they are stored. The first sorts
all 180 rows, because its leading sort column `printing_name` lives in the
joined `printing` table and no index on `price_history` can supply an order
defined by another relation.

The wall-clock difference is negligible (3.6 vs 3.4 ms) because 180 rows fit
comfortably in memory — and that is the honest reading. The result worth
reporting is not the timing but the **plan**: index-provided ordering is
available only when the requested order is a prefix of an available index's
order, and joining breaks that property. At 180 rows it costs nothing; the same
structure at 180,000 rows is the difference between a scan and a sort.

---

### F.2 E2 — Composite index column order on the 2.1M-row table

Q2 compares every card between two dates. The clustered key leads with
`printing_id`, which is exactly right for Q1 and exactly wrong here, because
the filter is an equality on `price_date` across all printings.

| physical design | median | rows touched | access method on `price_history` | covering |
|---|---:|---:|---|:--:|
| baseline (PK only) | 93.8 ms | 37,526 | `Table scan on s` drives; single-row PK lookups on `a` and `b` | no |
| `+ INDEX(price_date)` | 66.3 ms | 20,479 | index range scan on `a`; PK lookup for `b` | no |
| `+ INDEX(price_date, market_price)` | **23.3 ms** | **14,033** | `Covering index range scan on a using idx_ph_date_market over (price_date = '2026-10-29' AND 1.00 <= market_price)` | **yes** |
| `+ INDEX(market_price, price_date)` | 93.2 ms | 37,527 | `Table scan on c` drives — index unused | no |
| both indexes present | 23.1 ms | 14,033 | identical to the date-first plan | yes |

Four separate effects are visible, each isolated by one row of that table.

**Indexing the filtered column helps, but less than expected.** Adding
`INDEX(price_date)` cut the time by 29% and the rows touched by 45%. It does not
help more because the query needs a *second* row per printing: `b.price_date =
@as_of`. That lookup is served by the clustered index — and well, because
InnoDB appends the primary key to every secondary index, so the date index
already carries `printing_id` and the self-join partner is reachable without a
separate step.

**The second index column is where the real win is.** Extending the index to
`(price_date, market_price)` dropped the time from 66.3 ms to 23.3 ms — 4.0×
faster than baseline. The plan explains it: the access method becomes a
*covering* index range scan whose range is
`price_date = '2026-10-29' AND 1.00 <= market_price`, so the
`market_price >= 1.00` predicate is evaluated **inside the index**. Rows read
from that side fall from 12,146 to 3,391: the filtered-out rows are never
materialised from the clustered index at all.

**Column order is not a detail; the wrong order makes the index inert.**
`INDEX(market_price, price_date)` ran in 93.2 ms and touched 37,527 rows —
indistinguishable from the baseline's 93.8 ms and 37,526 rows. With
`market_price` leading, the equality predicate on `price_date` cannot use the
leading column, so the optimizer declined the index entirely and reverted to a
scan-driven plan (`Table scan on c`, 6,528 rows read sequentially). This is the
clearest result in the project: **the same two columns, in the other order,
bought nothing at all.**

**Given both, the optimizer chooses correctly.** With date-first and
market-first indexes both present, the chosen plan, the rows touched and the
time are identical to the date-first design alone (23.1 ms, 14,033 rows). Its
cost model correctly rejects the useless index here — which makes the failure in
§F.3 more interesting, not less.

One nuance worth stating because it looks like a contradiction: `Sort:
pct_change DESC` appears in **all five** plans and cannot be removed, since
`pct_change` is a computed expression. It is irrelevant to the comparison
because `LIMIT 25` keeps only 25 rows in the sort (`Sort_rows = 25` in every
design). The sort is unavoidable *and* negligible — which is why the sort column
of the summary table should not be read as a defect.

---

### F.3 E3 / D1 — Selectivity, and an index the optimizer refuses to use

Q5 filters one date and a price range, then orders by price with `LIMIT 50`.
Holding `idx_ph_date_market(price_date, market_price)` in place and sweeping
only the budget makes predicate selectivity the single variable. **free** is the
plan MySQL chose on its own; **forced** is the identical query with
`FORCE INDEX`.

| budget | rows matching | selectivity | optimizer's row estimate | key chosen (free) | free | forced | forced faster |
|---:|---:|---:|---:|---|---:|---:|---:|
| $0.10 | 571 | 4.6% | 571 | `idx_ph_date_market` | 1.4 ms | 1.6 ms | — |
| $0.25 | 5,790 | 47.0% | 5,790 | `idx_ph_date_market` | 1.1 ms | 1.2 ms | — |
| $0.40 | 7,908 | 64.2% | 7,908 | `idx_ph_date_market` | 1.1 ms | 1.2 ms | — |
| $0.50 | 8,186 | 66.5% | 8,186 | `idx_ph_date_market` | 1.1 ms | 1.2 ms | — |
| $0.75 | 8,640 | 70.2% | 8,640 | `idx_ph_date_market` | 1.2 ms | 1.4 ms | — |
| **$1.00** | 8,846 | **71.8%** | **5,387** | **none** | **88.4 ms** | **1.2 ms** | **72.8×** |
| $1.50 | 9,107 | 74.0% | 5,387 | none | 84.1 ms | 1.3 ms | 63.0× |
| $2.00 | 9,310 | 75.6% | 5,387 | none | 84.0 ms | 1.8 ms | 46.3× |
| $5.00 | 9,993 | 81.2% | 5,387 | none | 84.5 ms | 1.8 ms | 46.2× |
| $20.00 | 11,007 | 89.4% | 5,387 | none | 84.8 ms | 1.9 ms | 45.8× |
| $100.00 | 11,730 | 95.3% | 5,387 | none | 85.0 ms | 1.9 ms | 45.5× |
| $1,000.00 | 12,104 | 98.3% | 5,387 | none | 84.9 ms | 1.9 ms | 45.1× |

**There is a crossover, and it is a cliff rather than a slope.** The index is
used up to a budget of \$0.75 (70.2% of the day's rows) and abandoned from
\$1.00 (71.8%) onward. Between those two budgets the time jumps from 1.2 ms to
88.4 ms — a factor of 74 for a 1.6-percentage-point change in selectivity. The
plan does not degrade gradually; it is replaced. Below the threshold:
`Covering index range scan on ph`, no sort, roughly 366 rows touched. Above it:
`Table scan on c` driving the join, `Using temporary; Using filesort`, about
35,000 rows touched.

**The optimizer's estimate is the visible cause.** Up to \$0.75 its row estimate
is not merely close but *exact* — 571, 5,790, 7,908, 8,186, 8,640 match the
measured counts digit for digit, because a range on an index's leading columns
can be counted from the B+ tree itself. From \$1.00 onward the estimate freezes
at **5,387 for every budget**, including \$1,000, where 12,104 rows actually
match. That frozen number is the estimate for the *new* plan's driving table
(`card`, ~5,949 rows): once the optimizer has switched, it is no longer
estimating the price predicate at all.

**And here the optimizer is simply wrong.** Forcing the index at \$1.00 runs in
1.2 ms against the 88.4 ms of the plan it chose freely — **72.8× faster than its
own choice** — and forcing it remains between 1.2 and 1.9 ms at every budget up
to \$1,000, where 98.3% of rows match. That flatness is the explanation: with
`(price_date, market_price)` the index returns rows for the date already ordered
by `market_price`, so `ORDER BY market_price ASC LIMIT 50` is satisfied by
reading roughly the first fifty index entries and stopping, *regardless of how
many rows the predicate matches*. The cost model prices the index plan as a
range scan over all matching rows plus one clustered-index lookup per row, and
at ~72% selectivity that estimate exceeds a table scan. It does not credit the
plan for the `LIMIT` short-circuit that makes the real cost independent of
selectivity.

This is the project's direct answer to *why MySQL may decline an available
index*: not because the index is unsuitable, but because the estimated cost of
the plan it enables is computed without the early termination that makes that
plan cheap. Textbook selectivity reasoning — "high selectivity favours a scan" —
is the reasoning MySQL applied, and it is the reasoning that was wrong here.

Note also what §F.2 established: given a useless index, the optimizer correctly
ignored it. The failure is not a general inability to choose; it is specific to
a cost model that cannot see a `LIMIT` through an ordered index.

---

### F.4 E4 / D2 — A sort no index can provide, and external sorting observed

Q4 groups by `artist` and orders by `AVG(market_price)`.

| physical design | median | `Sort: c.artist` (grouping) | `Sort: avg_price` (ordering) | `Sort_rows` | `Sort_merge_passes` |
|---|---:|:--:|:--:|---:|---:|
| baseline | 57.3 ms | **yes** | yes | 5,233 | **1** |
| `+ INDEX(card.artist)` | 52.4 ms | **no** | yes | **143** | **0** |

The two sorts behave completely differently, and that contrast is the point.

**The grouping sort is removable.** With no index on `artist`, MySQL implements
`GROUP BY artist` by sorting the 5,233 qualifying card rows (`Sort: c.artist` in
the plan, preceded by `Table scan on c`). Adding `INDEX(card.artist)` removes
that operator entirely: the index returns rows already grouped by artist, and
`Sort_rows` falls from 5,233 to 143 — the 143 remaining sorted rows are the
*groups*, not the input.

**The ordering sort is not removable.** `Sort: avg_price DESC` is present in
both designs and in every design tested. Its sort key does not exist until
aggregation completes, so no index can supply the order. This is the direct
counterpart to §F.1: `ORDER BY price_date` there was free, because an index
stored that order; `ORDER BY AVG(market_price)` here cannot be, because no index
can store a value that is computed from many rows. "Add an index" is not the
answer to every sort.

**The spill is real, and follows `sort_buffer_size` as the theory says.** The
baseline reported `Sort_merge_passes = 1`: the sort did not fit in the 256 KB
sort buffer and was completed by merging runs. Sweeping the buffer size on the
baseline design confirms the mechanism:

| `sort_buffer_size` | median | `Sort_rows` | `Sort_merge_passes` |
|---|---:|---:|---:|
| 32 KB | 56.1 ms | 5,233 | 1 |
| 64 KB | 56.5 ms | 5,233 | 1 |
| 128 KB | 56.3 ms | 5,233 | 1 |
| 256 KB | 57.0 ms | 5,233 | 1 |
| 1024 KB | 54.8 ms | 5,233 | **0** |
| 8192 KB | 54.5 ms | 5,233 | **0** |

`Sort_rows` is constant at 5,233 across every buffer size — identical work — but
the merge pass appears below 1 MB and disappears at and above it. The threshold
for this sort lies between 256 KB and 1 MB. This is external merge sort as
covered in class, produced and removed on demand rather than quoted from a
single counter.

The timing effect is small (≈2 ms) because 5,233 rows merge in one pass and the
temporary data stays in the OS page cache — `Created_tmp_disk_tables` is 0
throughout. The *mechanism* is demonstrated; its cost at this scale is not
significant, and the report should not claim otherwise.

**Methodological note.** The first version of this sweep was invalid: it ran
with `INDEX(card.artist)` still built, which had already eliminated the grouping
sort, so it reported `Sort_merge_passes = 0` at every buffer size and appeared
to refute the mechanism. The sweep has to be run on the design that actually
sorts.

---

### F.5 E5 / D3 — A difference that turned out not to exist

Q3 joins five relations spanning three orders of magnitude: `pokemon` (1,025),
`card_pokemon` (5,472), `card` (6,527), `printing` (12,348),
`price_history` (2,145,792).

**The plan is the same in all three designs**, compared on operator structure
with cost and row annotations stripped. In every case the optimizer drives the
join from `pokemon`, the *smallest* relation, and walks down through indexed
nested-loop joins:

```
Sort: most_expensive DESC
  Group aggregate: max(ph.market_price), count(distinct c.card_id)
    Nested loop inner join
      Sort: pk.dex_number, pk.name  <- Table scan on pk (1,025 rows)
      Covering index lookup on cp using fk_cp_pokemon (dex_number=pk.dex_number)
      Single-row covering index lookup on c using PRIMARY
      Covering index lookup on p using fk_printing_card (card_id=cp.card_id)
      Single-row index lookup on ph using PRIMARY (printing_id=..., price_date=@as_of)
```

Every join is an indexed nested-loop join; no hash join appears. That is the
right choice and it explains why no new index helps: the fact-table access is
not a date range but a **single-row point lookup per printing**, and the
clustered key `(printing_id, price_date)` serves it exactly, with `price_date`
as its second column supplying the date equality. A secondary index on
`price_date` offers a worse path to the same row. Of the join algorithms
available in principle, a hash join on `price_history` would require building
over 2.1M rows to probe ~12,000 times; the optimizer's preference for indexed
nested loops over the small side is correct, and it never changed its mind.

The instructive part is what happened to the timings. Running five repetitions
per design (step 07) produced 75.6 → 83.5 → 97.2 ms, which reads as *adding
indexes made the query 29% slower*. Running eleven repetitions (step 10)
produced:

| physical design | median | min | max | std dev | plan structure |
|---|---:|---:|---:|---:|:--:|
| baseline (PK + FK indexes) | 74.5 ms | 73.7 | 75.3 | 0.4 | — |
| `+ INDEX(price_date)` | 64.3 ms | 64.1 | 82.1 | 5.1 | identical |
| `+ INDEX(price_date, market_price)` | 70.7 ms | 64.1 | 75.1 | 4.4 | identical |

The ordering **reversed between runs**: the design that was slowest became the
fastest. The between-design gaps (4–10 ms) are the same size as the
within-design standard deviations (4.4–5.1 ms), and the plans are structurally
identical, so there is no mechanism by which an index could have changed
execution.

**The conclusion is that there is no result here**, and reporting the first
run's numbers would have described measurement noise as a physical-design
finding. The safeguard that caught it was not a better timer but the plan
comparison: identical plans cannot produce different execution, so a measured
difference between them must be noise. Note also that the optimizer's
*estimated* cost fell from 18,308 to 15,646 when the date index was added, while
measured time did not improve — estimated cost and measured time are different
quantities and should not be substituted for one another.

---

### F.6 Summary of F

| experiment | finding | evidence |
|---|---|---|
| E1 | index-provided ordering is available only when the requested order is a prefix of an index's order; joining to another table breaks it | `Sort_rows` 180 → 0 |
| E2 | composite column **order** decides whether an index is used at all; the second column can make the index covering | 93.8 → 23.3 ms (4.0×); wrong order 93.2 ms ≡ baseline |
| E3 | at ~72% selectivity the optimizer abandons a usable index and is **72.8× slower** than forcing it, because its cost model does not credit `LIMIT` short-circuiting through an ordered index | estimate freezes at 5,387; forced 1.2 ms vs free 88.4 ms |
| E4 | a sort on an aggregate cannot be indexed away, while a sort implementing `GROUP BY` can; the spill to external merge sort tracks `sort_buffer_size` | `Sort_rows` 5,233 → 143; `Sort_merge_passes` 1 → 0 between 256 KB and 1 MB |
| E5 | no index effect exists; the apparent 29% slowdown was noise | identical plans, ordering reversed across runs, gaps ≈ std dev |

The single highest-leverage decision was not any index but the **clustered key**.
`PRIMARY KEY (printing_id, price_date)` made Q1 free (§F.1) and Q3's fact-table
access a point lookup (§F.5), while making Q2 and Q5 scan until a date-leading
secondary index was added (§F.2). No secondary index recovered what the
clustering gave away; they only mitigated it.

---

## H. Findings and lessons learned

### Database-design findings

* **The clustered key is the decision everything else works around.** Choosing
  `(printing_id, price_date)` made the most frequent user action free and made
  the cross-sectional queries expensive. Secondary indexes mitigated the second
  effect; none reversed it.
* **A surrogate key can be a physical optimisation rather than a modelling
  preference.** `printing_id` exists so that four bytes, not up to thirty-six,
  appear in 2.1M fact rows and in every secondary index built on them.
* **A foreign key does not always need its own index** — not when its column
  leads the primary key, which is why `price_history` has none for
  `printing_id`. Conversely, every *other* foreign key already has an index
  nobody declared (§F.0).
* **Model what the data does, not what the source permits.** `card_pokemon`
  measured 1:0..1 even though the API's array type implies M:N. Saying so, and
  justifying keeping the junction table anyway, is more defensible than
  repeating the proposal's claim.
* **Measure the data before choosing types.** Every column width came from the
  observed maximum; `number` stayed a `VARCHAR` because its values are labels
  (`TG05`, `006/165`); `supertype` became a 1-byte `ENUM` because it has
  exactly three values.

### Performance findings

The headline result is §F.3: a **72.8× penalty** from the optimizer declining a
usable index at 71.8% selectivity. The second is §F.2: the **same two columns in
the wrong order** produced an index worth nothing (93.2 ms versus the
baseline's 93.8 ms), while in the right order they produced a covering index and
a 4× speed-up.

Two hypotheses from §E.3 were wrong, and both are worth more than the ones that
were right:

* `INDEX(price_date)` was expected to be the main win for Q2. It gave 29%; the
  real win (4×) needed the second column so the predicate could be evaluated
  inside the index.
* `INDEX(printing.card_id)` was expected to help Q1 and Q3. It already existed,
  created silently by the foreign key, so the experiment measured noise and the
  index could not even be dropped afterwards.

### Unexpected optimizer behaviour

Three behaviours were not anticipated:

1. **A cliff, not a slope.** The index/scan switch happens between two adjacent
   budgets, \$0.75 and \$1.00 — 1.6 percentage points of selectivity for a 74×
   change in time.
2. **The row estimate stops tracking reality after the switch**, freezing at
   5,387 for every budget from \$1.00 to \$1,000 while the true count rises to
   12,104, because the frozen figure describes the new plan's driving table.
3. **Estimated cost and measured time moved in opposite directions** in §F.5:
   adding the date index lowered the estimated cost from 18,308 to 15,646 while
   measured time did not improve, since the plan never changed.

Against those, the optimizer was *right* in §F.2 to ignore the
`(market_price, price_date)` index. The lesson is not that it estimates badly,
but that its cost model has a specific blind spot: it does not credit a plan for
early termination under `LIMIT` through an ordered index.

### Data-engineering lessons

* **Silent integration bugs are the dangerous ones.** Stripping everything
  before a colon in set names collapsed `Celebrations: Classic Collection` and
  `30th Celebration: Classic Collection` onto one string and assigned two sets
  to a single TCGplayer group. Nothing would have raised an error; one set's
  prices would simply have been attached to another set's cards. The fix that
  matters is not the better matcher but the **assertion** that no group is
  claimed by two sets.
* **Fail on the first item, not the hundredth.** Twenty price archives
  downloaded and all twenty discarded, because the installed `py7zr` had no
  `read()` method. The guard added afterwards — abort if the first date fails —
  is the most valuable four lines in the pipeline.
* **Verify a free API's real limits before designing around it.** The proposal's
  entire fact table rested on a tier that returns three days of history.
* **An experiment must be run against the real baseline.** Both invalid
  measurements in this project came from assuming a starting state: indexes
  InnoDB had created without being asked (§F.0), and an index left in place
  during a sweep that it had already made pointless (§F.4).
* **A measured difference is not a result until the plan explains it.** §F.5.

### Limitations

* No per-condition prices and no sales volume: the TCGplayer daily feed
  publishes neither, so the proposal's `card_condition` and `volume` were
  dropped.
* `graded_sale` is designed but not populated — the only free graded source
  allows 100 credits/day over a 3-day window, which would cover a few dozen
  cards. Q6 is therefore a schema and a query, not a result.
* Warm-cache timings only (§F.0), which understate I/O-bound index benefits.
* 180 days of history, so the 180-day window cannot be compared against a
  longer one.
* 88.9% of in-scope printings resolve to a catalogue card; the remainder are
  loaded with `card_id NULL` and excluded from card-level queries.
* All timings come from one machine under one configuration (134 MB buffer pool);
  the crossover point in §F.3 is specific to that cost environment.

### Possible improvements

* **Test whether an index hint belongs in the application.** §F.3 shows
  `FORCE INDEX` winning by 45–73× across most of the budget range. The honest
  next step is to measure whether that holds across dates and buffer-pool
  states before putting a hint in production code.
* **Measure cold-cache performance** by restarting the server between runs, to
  separate saved I/O from saved CPU and test whether §F.5's non-result survives.
* **Partition `price_history` by date range** and compare partition pruning
  against the date-leading secondary index of §F.2 — the two solve the same
  problem differently.
* **Widen the scope to older sets**, which would both grow the fact table and
  actually exercise the M:N `card_pokemon` relationship that the current data
  leaves unused.
* **Materialise a daily summary table** for Q2 and Q4, and weigh its maintenance
  cost against the query cost it removes.
