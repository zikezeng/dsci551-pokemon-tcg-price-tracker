# Deep-dive follow-ups to the physical-design experiments

MySQL `8.4.13`; price_history 2,145,792 rows, 12,313 priced on the latest date; sort_buffer_size 256 KB, buffer pool 134 MB.


## D1 — The E3 plan flip: selectivity, and whether the optimizer was right to abandon the index

`idx_ph_date_market(price_date, market_price)` is present throughout. Only the budget changes, so predicate selectivity is the single variable. **free** = the plan MySQL chose on its own; **forced** = the same query with `FORCE INDEX(idx_ph_date_market)`.

| budget | rows matching | selectivity of the day | est. rows | key chosen (free) | free ms | forced ms | forced faster by | sort (free) |
|---:|---:|---:|---:|---|---:|---:|---:|:--:|
| $0.10 | 571 | 4.6% | 571 | `idx_ph_date_market` | 1.3 | 1.3 | 1.0x | no |
| $0.25 | 5,790 | 47.0% | 5,790 | `idx_ph_date_market` | 0.9 | 0.9 | 1.0x | no |
| $0.40 | 7,908 | 64.2% | 7,908 | `idx_ph_date_market` | 0.9 | 0.9 | 1.0x | no |
| $0.50 | 8,186 | 66.5% | 8,186 | `idx_ph_date_market` | 0.9 | 0.9 | 0.9x | no |
| $0.75 | 8,640 | 70.2% | 8,640 | `idx_ph_date_market` | 0.9 | 0.9 | 1.0x | no |
| $1.00 | 8,846 | 71.8% | 5,797 | `none` | 86.1 | 1.8 | **49.0x** | yes |
| $1.50 | 9,107 | 74.0% | 5,797 | `none` | 102.8 | 1.8 | **57.4x** | yes |
| $2.00 | 9,310 | 75.6% | 42 | `none` | 97.9 | 1.8 | **55.5x** | yes |
| $5.00 | 9,993 | 81.2% | 42 | `none` | 97.4 | 1.6 | **62.1x** | yes |
| $20.00 | 11,007 | 89.4% | 42 | `none` | 98.0 | 1.6 | **61.6x** | yes |
| $100.00 | 11,730 | 95.3% | 42 | `none` | 98.3 | 1.9 | **52.6x** | yes |
| $1,000.00 | 12,104 | 98.3% | 42 | `none` | 100.2 | 1.9 | **53.8x** | yes |

**Crossover.** The index is used up to a budget of $0.75 (70.2% of the day's rows) and abandoned from $1.00 (71.8%) onward.

**The optimizer's choice was not always the faster one.** At a budget of $5.00 the plan it chose freely ran in 97.4 ms while forcing the index ran in 1.6 ms — **62.1x faster than the plan it picked**. Discuss why: the cost model weighs the estimated number of random clustered-index lookups against a scan, and it cannot see that `ORDER BY market_price ... LIMIT 50` is satisfied by reading only the first entries of the index, so it overestimates the work the index plan implies.


## D2 — E4 sort anatomy: which sort an index can remove, and when the sort spills to disk

| design | median ms | `Sort: c.artist` present | `Sort: avg_price` present | Sort_rows | Sort_merge_passes | tmp tables on disk |
|---|---:|:--:|:--:|---:|---:|---:|
| baseline (no index on artist) | 57.3 | yes | yes | 5,233 | 1 | 0 |
| + INDEX(card.artist) | 52.4 | no | yes | 143 | 0 | 0 |

`Sort: avg_price` is present in **every** design: the sort key is an aggregate that does not exist until grouping completes, so no index can supply that order. A non-zero `Sort_merge_passes` means the sort did not fit in `sort_buffer_size` and was completed by merging runs — the external merge sort from class, observed rather than assumed.

### Does the spill follow `sort_buffer_size`?

Measured on the **baseline** design (no index on `card.artist`), because the index removes the grouping sort entirely and with it the spill.

| sort_buffer_size | median ms | Sort_rows | Sort_merge_passes |
|---|---:|---:|---:|
| 32 KB | 56.1 | 5,233 | 1 |
| 64 KB | 56.5 | 5,233 | 1 |
| 128 KB | 56.3 | 5,233 | 1 |
| 256 KB | 57.0 | 5,233 | 1 |
| 1024 KB | 54.8 | 5,233 | 0 |
| 8192 KB | 54.5 | 5,233 | 0 |


## D3 — E5: the three designs produced an identical plan, so is the timing difference real?

| design | median ms | min | max | std dev | plan identical to baseline |
|---|---:|---:|---:|---:|:--:|
| baseline (PK + FK indexes only) | 74.5 | 73.7 | 75.3 | 0.4 | yes |
| + INDEX(price_date) | 64.3 | 64.1 | 82.1 | 5.1 | yes |
| + INDEX(price_date, market_price) | 70.7 | 64.1 | 75.1 | 4.4 | yes |

'Plan identical' compares the operator tree with cost and row annotations stripped, so a plan counts as unchanged when its structure is unchanged even though its estimates moved.

With eleven runs per design, the spread WITHIN a design is the yardstick for the difference BETWEEN designs. Where the plans are structurally identical and the gap is comparable to the standard deviation, there is no index effect to report -- saying otherwise would be reading noise as a result.

