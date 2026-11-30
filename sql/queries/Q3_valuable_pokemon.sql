-- =====================================================================
-- Q3  MOST VALUABLE POKEMON
--
-- Application question
--   Which Pokemon characters carry the most valuable cards, and what are
--   the top cards for a chosen Pokemon? A collector who likes Charizard
--   wants to know what chasing it actually costs.
--
-- Database operations
--   5-table join reaching across BOTH data sources (PokeAPI species ->
--   junction -> card -> printing -> price), equality filter on one date,
--   aggregation, GROUP BY, HAVING, ORDER BY ... LIMIT.
--
-- Why it matters physically
--   This is the project's widest join, and the relation sizes differ by
--   three orders of magnitude: pokemon (~1k) and card_pokemon (~5.5k) are
--   tiny, printing is ~12k, price_history is ~2M. Section F discusses which
--   join algorithms could implement it, what join ORDER the optimizer picks,
--   and whether it drives the join from the small side (nested loop on
--   indexed keys) or builds a hash join on the large side.
--
--   Note the INNER JOIN through card_pokemon: it deliberately excludes the
--   1,055 Trainer and Energy cards that depict no species. That is correct
--   here -- they have no Pokemon to attribute value to -- and is contrasted
--   with Q4, where a LEFT JOIN decision goes the other way.
-- =====================================================================
USE pokemon_tcg;

SET @as_of = (SELECT MAX(price_date) FROM price_history);

-- Q3a: the Pokemon leaderboard --------------------------------------------
SELECT  pk.dex_number,
        pk.name                                      AS pokemon,
        pk.primary_type,
        pk.generation,
        COUNT(DISTINCT c.card_id)                    AS cards_in_scope,
        ROUND(MAX(ph.market_price), 2)               AS most_expensive_card,
        ROUND(AVG(ph.market_price), 2)               AS avg_printing_price
FROM    pokemon        pk
JOIN    card_pokemon   cp ON cp.dex_number  = pk.dex_number
JOIN    card           c  ON c.card_id      = cp.card_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
                         AND ph.price_date  = @as_of
WHERE   ph.market_price IS NOT NULL
GROUP BY pk.dex_number, pk.name, pk.primary_type, pk.generation
HAVING  cards_in_scope >= 3
ORDER BY most_expensive_card DESC
LIMIT 25;

-- Q3b: drill-down -- the top cards for one chosen Pokemon ------------------
SET @pokemon = 'Charizard';

SELECT  c.name                                       AS card_name,
        s.name                                       AS set_name,
        s.release_date,
        c.rarity,
        c.artist,
        p.printing_name,
        ROUND(ph.market_price, 2)                    AS price_now
FROM    pokemon        pk
JOIN    card_pokemon   cp ON cp.dex_number  = pk.dex_number
JOIN    card           c  ON c.card_id      = cp.card_id
JOIN    card_set       s  ON s.set_id       = c.set_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
                         AND ph.price_date  = @as_of
WHERE   pk.name = @pokemon
  AND   ph.market_price IS NOT NULL
ORDER BY ph.market_price DESC
LIMIT 20;

-- Q3c: value by Pokemon TYPE (uses the PokeAPI attributes directly) --------
SELECT  pk.primary_type,
        COUNT(DISTINCT pk.dex_number)                AS species,
        COUNT(DISTINCT c.card_id)                    AS cards,
        ROUND(AVG(ph.market_price), 2)               AS avg_price,
        ROUND(MAX(ph.market_price), 2)               AS max_price
FROM    pokemon        pk
JOIN    card_pokemon   cp ON cp.dex_number  = pk.dex_number
JOIN    card           c  ON c.card_id      = cp.card_id
JOIN    printing       p  ON p.card_id      = c.card_id
JOIN    price_history  ph ON ph.printing_id = p.printing_id
                         AND ph.price_date  = @as_of
WHERE   ph.market_price IS NOT NULL
  AND   pk.primary_type IS NOT NULL
GROUP BY pk.primary_type
ORDER BY avg_price DESC;
