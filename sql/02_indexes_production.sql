-- =====================================================================
-- Production physical design: the indexes kept after the experiments.
--
-- sql/01_schema.sql deliberately creates NO tuning index, so that every
-- experiment in src/07_run_experiments.py has an honest "before". This file
-- is the "after": the indexes the measurements justified keeping.
--
-- ORDER OF OPERATIONS
--   1. sql/01_schema.sql      baseline
--   2. src/06_load_mysql.py   load
--   3. src/07_run_experiments.py + src/10_deepdive.py   measure on the baseline
--   4. THIS FILE              apply the physical design the measurements chose
--
-- Applying this file before step 3 contaminates the baseline and makes the
-- experiments meaningless. src/07_run_experiments.py refuses to run when these
-- indexes are present, for that reason.
-- =====================================================================
USE pokemon_tcg;

-- ---------------------------------------------------------------------
-- KEPT: idx_ph_date_market (price_date, market_price)
--
-- Evidence: experiment E2 (results/experiments_summary.md).
--   Q2 top movers, 2,145,792-row table
--     baseline (PK only)                 93.8 ms   37,526 rows touched
--     INDEX(price_date)                  66.3 ms   20,479 rows touched
--     INDEX(price_date, market_price)    23.3 ms   14,033 rows touched   <-- kept
--     INDEX(market_price, price_date)    93.2 ms   37,527 rows touched
--
-- Why this one and not INDEX(price_date):
--   the second column lets the predicate market_price >= 1.00 be evaluated
--   inside the index, making the access a COVERING index range scan. Rows read
--   from the fact table fall from 12,146 to 3,391 because filtered-out rows are
--   never materialised from the clustered index at all. 4.0x faster than the
--   baseline, 2.8x faster than indexing price_date alone.
--
-- Why column order is this way round:
--   the workload's predicate on price_date is an EQUALITY. With market_price
--   leading, that equality cannot use the leading column, the optimizer
--   declines the index and reverts to a scan -- measured at 93.2 ms, i.e. the
--   baseline. The same two columns in the other order are worth nothing.
--
-- Also serves:
--   Q5 budget finder, where it additionally supplies the ORDER BY market_price
--   ordering, so LIMIT 50 can stop after ~50 index entries (1.2-1.9 ms at every
--   budget tested). See the caveat in E3/D1 below.
--
-- Cost of keeping it: one more index to maintain on the largest table. The
-- data is append-only (one batch of ~12,000 rows per day), so write
-- amplification is a daily bulk insert, not a transactional hot path.
-- ---------------------------------------------------------------------
CREATE INDEX idx_ph_date_market ON price_history (price_date, market_price);


-- ---------------------------------------------------------------------
-- NOT KEPT, and why -- the rejected designs are part of the decision.
--
--   INDEX(price_date)              superseded by the composite above.
--   INDEX(market_price, price_date) wrong leading column; measured identical
--                                   to having no index at all.
--   INDEX(card.artist)             removes the GROUP BY sort in Q4
--                                   (Sort_rows 5,233 -> 143, and the external
--                                   merge pass disappears), but the measured
--                                   gain is ~5 ms on a 57 ms query because the
--                                   ORDER BY AVG(...) sort remains and cannot
--                                   be indexed away. Not kept: the write cost
--                                   on every card insert is not repaid by 5 ms
--                                   on a leaderboard screen. Revisit if the
--                                   catalogue grows by an order of magnitude.
--   INDEX(printing.card_id)        already exists -- InnoDB creates it to
--                                   enforce the foreign key. Adding it again is
--                                   a duplicate that cannot even be dropped
--                                   (error 1553).
--   anything on price_history.printing_id
--                                  redundant: it is the leftmost column of the
--                                  clustered primary key.
-- ---------------------------------------------------------------------

-- A known limitation of this design, carried from experiment E3/D1:
-- above roughly 72% selectivity on market_price the optimizer stops using
-- idx_ph_date_market for Q5 and reverts to a scan-driven plan that measured
-- 45-73x slower than forcing the index. The index is still the right thing to
-- keep -- it is what makes the low-budget path fast -- but the application
-- should not assume it will be used at every budget. See report section F.3.

SELECT table_name, index_name, seq_in_index, column_name
FROM information_schema.statistics
WHERE table_schema = 'pokemon_tcg' AND table_name = 'price_history'
ORDER BY index_name, seq_in_index;
