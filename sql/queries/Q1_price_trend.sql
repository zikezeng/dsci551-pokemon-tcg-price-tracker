-- =====================================================================
-- Q1  PRICE TREND FOR ONE CARD
--
-- Application question
--   A collector opens one card ("Charizard ex from Pokemon 151") and asks:
--   what does it sell for today, and how has that moved over the last 30,
--   90 and 180 days? Each printing (Normal / Holofoil / Reverse Holofoil)
--   trades separately, so the answer must be per printing.
--
--   This is the single most frequent action in the application: it is what
--   the card detail page and its price chart are built on.
--
-- Database operations
--   equality filter on card_id, range filter on price_date, 2 joins,
--   ordering by (printing, date).
--
-- Why it matters physically
--   price_history is clustered on PRIMARY KEY (printing_id, price_date), so
--   all 180 daily rows for one printing are physically adjacent. This query
--   should therefore be a short contiguous range scan of the clustered
--   index, and ORDER BY price_date should need no sort at all. Section F
--   verifies both claims with EXPLAIN ANALYZE.
-- =====================================================================
USE pokemon_tcg;

SET @card   = 'sv3pt5-6';                                  -- Charizard ex, Pokemon 151
SET @as_of  = (SELECT MAX(price_date) FROM price_history);

-- Q1a: the full series behind the price chart ------------------------------
SELECT  p.printing_name,
        ph.price_date,
        ph.market_price,
        ph.low_price,
        ph.high_price
FROM    printing       p
JOIN    price_history  ph ON ph.printing_id = p.printing_id
WHERE   p.card_id    = @card
  AND   ph.price_date >= @as_of - INTERVAL 180 DAY
ORDER BY p.printing_name, ph.price_date;

-- Q1b: the 30 / 90 / 180-day summary shown above the chart ----------------
SELECT  c.name,
        s.name                                                   AS set_name,
        c.rarity,
        p.printing_name,
        MAX(CASE WHEN ph.price_date = @as_of                       THEN ph.market_price END) AS price_now,
        MAX(CASE WHEN ph.price_date = @as_of - INTERVAL  30 DAY    THEN ph.market_price END) AS price_30d_ago,
        MAX(CASE WHEN ph.price_date = @as_of - INTERVAL  90 DAY    THEN ph.market_price END) AS price_90d_ago,
        MAX(CASE WHEN ph.price_date = @as_of - INTERVAL 180 DAY    THEN ph.market_price END) AS price_180d_ago
FROM    card           c
JOIN    card_set       s  ON s.set_id      = c.set_id
JOIN    printing       p  ON p.card_id     = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
WHERE   c.card_id = @card
  AND   ph.price_date IN (@as_of,
                          @as_of - INTERVAL  30 DAY,
                          @as_of - INTERVAL  90 DAY,
                          @as_of - INTERVAL 180 DAY)
GROUP BY c.name, s.name, c.rarity, p.printing_name
ORDER BY p.printing_name;
