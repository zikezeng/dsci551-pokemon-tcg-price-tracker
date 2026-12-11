-- =====================================================================
-- DEMO SECTION B — the database
-- Pure SQL: works in the mysql CLI, MySQL Workbench, VS Code, anywhere.
-- Run one statement at a time and talk over each result.
-- =====================================================================
USE pokemon_tcg;


-- ───────────────────────────────────────────────── 1. IMPLEMENTED SCHEMA
SHOW TABLES;

-- the columns of the table that matters
DESCRIBE price_history;

-- its keys. PRIMARY = (printing_id, price_date): InnoDB clusters the table
-- on this, so it decides the physical layout, not just uniqueness.
SHOW INDEX FROM price_history;


-- ───────────────────────────────── 2. REPRESENTATIVE DATA + RELATIONSHIPS
-- One card traced through every relationship in the schema.
SET @card = 'sv3pt5-133';        -- Eevee, from the set "151".
                                 -- Chosen because it has TWO printings (Normal and
                                 -- Reverse Holofoil) that trade at different prices,
                                 -- and it depicts a species, so the PokeAPI join
                                 -- returns a row. A Double Rare such as Charizard ex
                                 -- has only one printing and no Normal variant.

-- 2a. the card, and the set it belongs to
SELECT c.card_id, c.name, c.rarity, c.artist,
       s.name AS set_name, s.release_date
FROM   card c
JOIN   card_set s ON s.set_id = c.set_id
WHERE  c.card_id = @card;

-- 2b. its printings — the same card sells as several products,
--     at very different prices. This is why price history hangs off
--     printing and not off card.
SELECT p.printing_id, p.printing_name, p.product_id
FROM   printing p
WHERE  p.card_id = @card
ORDER BY p.printing_name;

-- 2c. the species it depicts — this row comes from PokeAPI,
--     a completely different source.
SELECT pk.dex_number, pk.name, pk.primary_type, pk.generation
FROM   card_pokemon cp
JOIN   pokemon pk ON pk.dex_number = cp.dex_number
WHERE  cp.card_id = @card;

-- 2d. the prices themselves — one row per printing per day
SELECT p.printing_name, ph.price_date,
       ph.market_price, ph.low_price, ph.high_price
FROM   printing p
JOIN   price_history ph ON ph.printing_id = p.printing_id
WHERE  p.card_id = @card
  AND  ph.price_date >= (SELECT MAX(price_date) FROM price_history) - INTERVAL 4 DAY
ORDER BY p.printing_name, ph.price_date;

-- 2e. how much history this ONE card carries
SELECT COUNT(*) AS price_rows_for_this_one_card
FROM   printing p
JOIN   price_history ph ON ph.printing_id = p.printing_id
WHERE  p.card_id = @card;


-- ─────────────────────────────────────────── 3. APPROXIMATE DATABASE SIZE
SELECT table_name,
       table_rows,
       ROUND(data_length  / 1024 / 1024, 1) AS data_mb,
       ROUND(index_length / 1024 / 1024, 1) AS index_mb
FROM   information_schema.tables
WHERE  table_schema = 'pokemon_tcg'
ORDER BY data_length DESC;
