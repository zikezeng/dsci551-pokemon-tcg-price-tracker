-- Section B of the demo: representative data traced through the relationships.
-- One card, its printings, and its prices -- the whole chain in three results.
USE pokemon_tcg;
SET @card = 'sv3pt5-6';   -- Charizard ex, from the set "151"

SELECT '1. the card, and the set it belongs to' AS step;
SELECT c.card_id, c.name, c.rarity, c.artist, s.name AS set_name, s.release_date
FROM   card c JOIN card_set s ON s.set_id = c.set_id
WHERE  c.card_id = @card;

SELECT '2. its printings -- the same card sells as three different products' AS step;
SELECT p.printing_id, p.printing_name, p.product_id
FROM   printing p WHERE p.card_id = @card ORDER BY p.printing_name;

SELECT '3. the Pokemon it depicts (from PokeAPI, a different source)' AS step;
SELECT pk.dex_number, pk.name, pk.primary_type, pk.generation
FROM   card_pokemon cp JOIN pokemon pk ON pk.dex_number = cp.dex_number
WHERE  cp.card_id = @card;

SELECT '4. price history -- one row per printing per day, 180 days each' AS step;
SELECT p.printing_name, ph.price_date, ph.market_price, ph.low_price, ph.high_price
FROM   printing p JOIN price_history ph ON ph.printing_id = p.printing_id
WHERE  p.card_id = @card
  AND  ph.price_date >= (SELECT MAX(price_date) FROM price_history) - INTERVAL 4 DAY
ORDER BY p.printing_name, ph.price_date;

SELECT '5. how many price rows this one card has' AS step;
SELECT COUNT(*) AS price_rows_for_this_card
FROM   printing p JOIN price_history ph ON ph.printing_id = p.printing_id
WHERE  p.card_id = @card;
