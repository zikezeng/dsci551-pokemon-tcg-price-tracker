-- =====================================================================
-- Q2  TOP MOVERS OVER A PERIOD
--
-- Application question
--   Which cards gained or lost the most value over the last 30 days, and
--   which sets moved the most as a whole? This is the "what is hot right
--   now" screen, and it is how a collector decides what to buy or sell.
--
-- Database operations
--   self-join of price_history on two specific dates, 3 further joins,
--   computed percentage, ORDER BY ... LIMIT, and a GROUP BY roll-up to set
--   level in Q2b.
--
-- Why it matters physically  <-- this is the central experiment of the project
--   Q1 reads one printing across many dates; Q2 reads MANY printings on two
--   fixed dates. The clustered key (printing_id, price_date) has the wrong
--   leading column for that, so in the baseline design both sides of the
--   self-join must scan the whole ~2M-row table.
--
--   Section F compares, on exactly this query:
--       no index  vs  INDEX(price_date)
--                 vs  INDEX(price_date, market_price)
--                 vs  INDEX(market_price, price_date)
--   which isolates index selection, composite column ORDER, and whether a
--   covering index can avoid touching the clustered index at all.
--
--   Noise filter: a card that moved from $0.02 to $0.10 is a 400% "gain"
--   but is not a real signal, so price_then >= 1.00 is required. That
--   predicate also gives Section F a second, tunable selectivity knob.
-- =====================================================================
USE pokemon_tcg;

SET @as_of  = (SELECT MAX(price_date) FROM price_history);
SET @d_then = @as_of - INTERVAL 30 DAY;
SET @min_price = 1.00;

-- Q2a: biggest movers, card level -----------------------------------------
SELECT  c.name,
        s.name                                                   AS set_name,
        c.rarity,
        p.printing_name,
        a.market_price                                           AS price_then,
        b.market_price                                           AS price_now,
        b.market_price - a.market_price                           AS abs_change,
        ROUND(100.0 * (b.market_price - a.market_price) / a.market_price, 1) AS pct_change
FROM    price_history  a
JOIN    price_history  b  ON b.printing_id = a.printing_id
                         AND b.price_date  = @as_of
JOIN    printing       p  ON p.printing_id = a.printing_id
JOIN    card           c  ON c.card_id     = p.card_id
JOIN    card_set       s  ON s.set_id      = c.set_id
WHERE   a.price_date    = @d_then
  AND   a.market_price >= @min_price
  AND   b.market_price IS NOT NULL
ORDER BY pct_change DESC
LIMIT 25;

-- Q2b: the same movement rolled up to set level ---------------------------
SELECT  s.set_id,
        s.name                                                   AS set_name,
        s.release_date,
        COUNT(*)                                                 AS printings_priced,
        ROUND(AVG(a.market_price), 2)                            AS avg_price_then,
        ROUND(AVG(b.market_price), 2)                            AS avg_price_now,
        ROUND(100.0 * (SUM(b.market_price) - SUM(a.market_price))
                    / SUM(a.market_price), 2)                    AS pct_change_value
FROM    price_history  a
JOIN    price_history  b  ON b.printing_id = a.printing_id
                         AND b.price_date  = @as_of
JOIN    printing       p  ON p.printing_id = a.printing_id
JOIN    card           c  ON c.card_id     = p.card_id
JOIN    card_set       s  ON s.set_id      = c.set_id
WHERE   a.price_date    = @d_then
  AND   a.market_price IS NOT NULL
  AND   b.market_price IS NOT NULL
GROUP BY s.set_id, s.name, s.release_date
HAVING  printings_priced >= 50
ORDER BY pct_change_value DESC;
