-- =====================================================================
-- Q6  GRADING PREMIUM
--
-- Application question
--   A raw card sells for X. Graded PSA 10, the same card sells for Y. Is
--   paying ~$20 per card to have it graded worth it? And does the premium
--   differ by rarity, by set, or between grading companies?
--
--   This is the decision a collector actually loses money on, so it is the
--   query the application exists to answer.
--
-- Database operations
--   join across two independently sourced fact tables (graded_sale from
--   PokemonPriceTracker/eBay, price_history from TCGplayer), equality
--   filters, computed ratio, aggregation by rarity in Q6b.
--
-- Why it matters physically
--   graded_sale is small and price_history is large, so this is the
--   clearest small-table-drives-large-table case in the workload: the
--   optimizer should start from graded_sale and probe price_history through
--   an index rather than scanning 2M rows. Section F confirms the join
--   order chosen and what happens to it when the supporting index is
--   dropped.
--
-- STATUS: DESIGNED BUT NOT POPULATED -- read this before running.
--   `graded_sale` is modelled and created by the schema, and the SQL below is
--   written and validated, but the table is EMPTY in the submitted database.
--
--   Reason: TCGplayer, the source of all other prices here, does not publish
--   graded sale prices at all. The only free source found was the
--   PokemonPriceTracker API, whose free tier allows 100 credits/day with a
--   3-day history window -- enough for a few dozen cards, which would make
--   any result here a statement about an arbitrary handful of cards rather
--   than about grading economics. Rather than report a figure computed from
--   that, the component is left unpopulated and declared in the report's
--   limitations.
--
--   What this file still contributes: it documents how the schema supports
--   the question -- a join across two INDEPENDENTLY SOURCED fact tables
--   (graded_sale from eBay via PokemonPriceTracker, price_history from
--   TCGplayer) sharing only card_id. Running it returns zero rows.
-- =====================================================================
USE pokemon_tcg;

SET @as_of = (SELECT MAX(price_date) FROM price_history);

-- Q6a: raw vs graded, card by card ----------------------------------------
SELECT  c.name                                       AS card_name,
        s.name                                       AS set_name,
        c.rarity,
        g.grader,
        g.grade,
        ROUND(r.market_price, 2)                     AS raw_price,
        ROUND(g.avg_price, 2)                        AS graded_price,
        ROUND(g.avg_price - r.market_price, 2)       AS premium_abs,
        ROUND(g.avg_price / r.market_price, 2)       AS premium_multiple,
        g.sale_count
FROM    graded_sale    g
JOIN    card           c  ON c.card_id      = g.card_id
JOIN    card_set       s  ON s.set_id       = c.set_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  r  ON r.printing_id  = p.printing_id
                         AND r.price_date   = @as_of
WHERE   g.grader = 'PSA'
  AND   g.grade  = 10.0
  AND   r.market_price > 0
ORDER BY premium_multiple DESC
LIMIT 25;

-- Q6b: does the premium depend on rarity? ---------------------------------
SELECT  c.rarity,
        COUNT(*)                                     AS observations,
        ROUND(AVG(r.market_price), 2)                AS avg_raw_price,
        ROUND(AVG(g.avg_price), 2)                   AS avg_psa10_price,
        ROUND(AVG(g.avg_price / r.market_price), 2)  AS avg_premium_multiple
FROM    graded_sale    g
JOIN    card           c  ON c.card_id      = g.card_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  r  ON r.printing_id  = p.printing_id
                         AND r.price_date   = @as_of
WHERE   g.grader = 'PSA'
  AND   g.grade  = 10.0
  AND   r.market_price > 0
  AND   c.rarity IS NOT NULL
GROUP BY c.rarity
HAVING  observations >= 3
ORDER BY avg_premium_multiple DESC;

-- Q6c: do grading companies command different prices? ---------------------
SELECT  g.grader,
        g.grade,
        COUNT(*)                                     AS observations,
        ROUND(AVG(g.avg_price), 2)                   AS avg_graded_price,
        ROUND(AVG(g.avg_price / r.market_price), 2)  AS avg_premium_multiple
FROM    graded_sale    g
JOIN    printing       p  ON p.card_id      = g.card_id
JOIN    price_history  r  ON r.printing_id  = p.printing_id
                         AND r.price_date   = @as_of
WHERE   r.market_price > 0
  AND   g.grade >= 9.0
GROUP BY g.grader, g.grade
HAVING  observations >= 3
ORDER BY g.grader, g.grade DESC;
