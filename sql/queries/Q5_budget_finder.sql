-- =====================================================================
-- Q5  BUDGET FINDER
--
-- Application question
--   "I have $20. Which Illustration Rare cards can I actually afford right
--   now, cheapest first?" -- and the variant: within that budget, which
--   have risen the most? This is how a collector with a fixed budget
--   decides what to buy, and it is the search screen of the application.
--
-- Database operations
--   equality filter on date + RANGE filter on price, optional attribute
--   filters (rarity / set / Pokemon), 3-4 joins, ORDER BY price ... LIMIT.
--
-- Why it matters physically  <-- the SELECTIVITY experiment
--   Card prices are extremely skewed: most printings are near-worthless
--   bulk and a few chase cards run into the hundreds. So the SAME query
--   shape has wildly different selectivity depending on the budget:
--       market_price <= 0.50   matches a large fraction of all rows
--       market_price <= 20     matches a moderate fraction
--       market_price >= 200    matches a tiny fraction
--   Section F runs this query across that whole range against
--   INDEX(price_date, market_price) and records where MySQL switches from
--   index access to a full scan, which is the textbook demonstration that
--   the optimizer's choice depends on estimated selectivity and not on the
--   query text. Running EXPLAIN at several budgets on ONE index is the
--   cleanest selectivity evidence in the project.
-- =====================================================================
USE pokemon_tcg;

SET @as_of  = (SELECT MAX(price_date) FROM price_history);
SET @budget = 20.00;
SET @rarity = 'Illustration Rare';      -- set to NULL to ignore this filter

-- Q5a: what can I afford, cheapest first ----------------------------------
SELECT  c.name                                       AS card_name,
        s.name                                       AS set_name,
        c.rarity,
        c.artist,
        p.printing_name,
        ROUND(ph.market_price, 2)                    AS price_now
FROM    price_history  ph
JOIN    printing       p  ON p.printing_id = ph.printing_id
JOIN    card           c  ON c.card_id     = p.card_id
JOIN    card_set       s  ON s.set_id      = c.set_id
WHERE   ph.price_date   = @as_of
  AND   ph.market_price <= @budget
  AND   ph.market_price IS NOT NULL
  AND   (@rarity IS NULL OR c.rarity = @rarity)
ORDER BY ph.market_price ASC
LIMIT 50;

-- Q5b: within budget, which are climbing fastest --------------------------
SET @d_then = @as_of - INTERVAL 30 DAY;

SELECT  c.name                                       AS card_name,
        s.name                                       AS set_name,
        c.rarity,
        p.printing_name,
        ROUND(a.market_price, 2)                     AS price_then,
        ROUND(b.market_price, 2)                     AS price_now,
        ROUND(100.0 * (b.market_price - a.market_price) / a.market_price, 1) AS pct_change
FROM    price_history  b
JOIN    price_history  a  ON a.printing_id = b.printing_id
                         AND a.price_date  = @d_then
JOIN    printing       p  ON p.printing_id = b.printing_id
JOIN    card           c  ON c.card_id     = p.card_id
JOIN    card_set       s  ON s.set_id      = c.set_id
WHERE   b.price_date    = @as_of
  AND   b.market_price <= @budget
  AND   a.market_price >= 1.00
ORDER BY pct_change DESC
LIMIT 25;
