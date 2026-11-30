-- =====================================================================
-- Q4  ARTIST LEADERBOARD
--
-- Application question
--   Which illustrators' cards hold the most value on average, and which of
--   a chosen artist's cards are worth the most? Artist has become a real
--   driver of price in modern sets (illustration rares are collected by
--   artist), so this is a genuine browsing axis, not a checklist query.
--
-- Database operations
--   3 joins, filter on one date, GROUP BY a VARCHAR(128) column with 288
--   distinct values, aggregation, HAVING, ORDER BY an AGGREGATE ... LIMIT.
--
-- Why it matters physically
--   Grouping and then ordering by AVG(market_price) cannot be served by any
--   index: the sort key does not exist until the aggregate is computed, so
--   MySQL must materialise the groups and sort them. Section F uses this
--   query as the clean example of an UNAVOIDABLE explicit sort (filesort),
--   in contrast with Q1, where an index provides the order for free, and
--   examines whether the grouping itself is done by sort or by hash, and
--   when the sort spills from sort_buffer_size to disk (external sorting).
--
--   artist IS NULL for 1,437 of 6,527 cards. Those rows are excluded, and
--   the report states what fraction of the catalogue that removes -- an
--   artist leaderboard built over unattributed cards would be wrong.
-- =====================================================================
USE pokemon_tcg;

SET @as_of = (SELECT MAX(price_date) FROM price_history);

-- Q4a: the leaderboard ----------------------------------------------------
SELECT  c.artist,
        COUNT(DISTINCT c.card_id)                    AS cards,
        COUNT(DISTINCT c.set_id)                     AS sets_worked_on,
        ROUND(AVG(ph.market_price), 2)               AS avg_price,
        ROUND(MAX(ph.market_price), 2)               AS most_expensive,
        ROUND(SUM(ph.market_price), 2)               AS total_catalogue_value
FROM    card           c
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
                         AND ph.price_date  = @as_of
WHERE   c.artist IS NOT NULL
  AND   ph.market_price IS NOT NULL
GROUP BY c.artist
HAVING  cards >= 10
ORDER BY avg_price DESC
LIMIT 20;

-- Q4b: drill-down -- one artist's most valuable work -----------------------
SET @artist = 'PLANETA Mochizuki';

SELECT  c.name                                       AS card_name,
        s.name                                       AS set_name,
        c.rarity,
        p.printing_name,
        ROUND(ph.market_price, 2)                    AS price_now
FROM    card           c
JOIN    card_set       s  ON s.set_id       = c.set_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
                         AND ph.price_date  = @as_of
WHERE   c.artist = @artist
  AND   ph.market_price IS NOT NULL
ORDER BY ph.market_price DESC
LIMIT 20;
