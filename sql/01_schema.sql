-- =====================================================================
-- DSCI 551 Fall 2026 Course Project
-- Pokemon TCG Price Tracker -- relational schema (MySQL 8 / InnoDB)
-- Zike Zeng
--
-- IMPORTANT: this file creates the BASELINE physical design on purpose.
-- It defines primary keys and the foreign keys the application needs, and
-- NOTHING ELSE. Every performance index is added later, one at a time, in
-- sql/experiments/, so that each index experiment has an honest "before"
-- measurement. Do not add tuning indexes to this file.
-- =====================================================================

DROP DATABASE IF EXISTS pokemon_tcg;
CREATE DATABASE pokemon_tcg
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;   -- card names contain 'Pokemon' with an accent
USE pokemon_tcg;


-- ---------------------------------------------------------------------
-- card_set : one English expansion. 42 rows (sets released 2021-10-01+).
--
-- set_id is the natural key from the Pokemon TCG API ('sv3pt5', 'cel25').
-- It is short, stable and already used by every downstream source, so a
-- surrogate integer key would add a join without adding value.
--
-- tcg_group_id links the catalogue side (Pokemon TCG API) to the price side
-- (TCGplayer/TCGCSV, where a set is called a "group"). It is nullable
-- because a set may have no TCGplayer group, and UNIQUE because the
-- relationship is 1:1.
-- ---------------------------------------------------------------------
CREATE TABLE card_set (
    set_id          VARCHAR(16)     NOT NULL,
    name            VARCHAR(64)     NOT NULL,
    series          VARCHAR(32)     NOT NULL,
    release_date    DATE            NOT NULL,
    printed_total   SMALLINT UNSIGNED   NULL,
    total           SMALLINT UNSIGNED   NULL,
    tcg_group_id    INT UNSIGNED        NULL,
    PRIMARY KEY (set_id),
    UNIQUE KEY uq_card_set_group (tcg_group_id)
) ENGINE=InnoDB;


-- ---------------------------------------------------------------------
-- card : one printed card in the catalogue. ~6,527 rows.
--
-- Data-type notes (measured against the real data before choosing):
--   name    longest observed 37 chars  -> VARCHAR(64)
--   artist  longest observed 91 chars  -> VARCHAR(128), NULL for 1,437 cards
--           (secret-rare and some promo cards credit no illustrator)
--   rarity  longest observed 25 chars, 39 distinct values, NULL for 15 cards
--   supertype has exactly 3 values -> ENUM (1 byte) instead of VARCHAR
--   number  is a PRINTED label, not a number ('1', '6', 'TG05', 'SV001'),
--           so it is VARCHAR, never an integer.
--
-- (set_id, number) is NOT unique: four reprint sets (cel25c, me55c,
-- zsv10pt5) contain several distinct cards sharing one printed number, so
-- card_id from the source API stays the primary key.
-- ---------------------------------------------------------------------
CREATE TABLE card (
    card_id         VARCHAR(24)     NOT NULL,
    set_id          VARCHAR(16)     NOT NULL,
    name            VARCHAR(64)     NOT NULL,
    number          VARCHAR(16)     NOT NULL,
    rarity          VARCHAR(32)         NULL,
    supertype       ENUM('Pokémon','Trainer','Energy') NOT NULL,
    subtypes        VARCHAR(64)         NULL,
    types           VARCHAR(32)         NULL,
    artist          VARCHAR(128)        NULL,
    hp              SMALLINT UNSIGNED   NULL,
    regulation_mark CHAR(1)             NULL,
    PRIMARY KEY (card_id),
    CONSTRAINT fk_card_set FOREIGN KEY (set_id) REFERENCES card_set(set_id)
) ENGINE=InnoDB;
-- InnoDB creates an index on card(set_id) automatically to enforce the FK.
-- That index is a side effect of referential integrity, not a tuning choice.


-- ---------------------------------------------------------------------
-- pokemon : one species from PokeAPI. ~1,025 rows.
-- dex_number is the national Pokedex number and is the natural key.
-- ---------------------------------------------------------------------
CREATE TABLE pokemon (
    dex_number      SMALLINT UNSIGNED   NOT NULL,
    name            VARCHAR(48)     NOT NULL,
    primary_type    VARCHAR(16)         NULL,
    secondary_type  VARCHAR(16)         NULL,
    generation      TINYINT UNSIGNED    NULL,
    PRIMARY KEY (dex_number)
) ENGINE=InnoDB;


-- ---------------------------------------------------------------------
-- card_pokemon : which species a card depicts. ~5,472 rows.
--
-- Design decision worth defending in the report: the Pokemon TCG API models
-- nationalPokedexNumbers as an ARRAY, i.e. a card may depict several species
-- (older TAG TEAM cards such as "Pikachu & Zekrom GX" do). Within this
-- project's 2021-10 onward scope, measurement shows EVERY card references at
-- most one species, so the relationship is in practice 1:0..1 rather than
-- M:N. The junction table is kept because (a) it stays faithful to the
-- source's cardinality, (b) it keeps the design correct if the scope is
-- widened to older sets, and (c) 1,055 cards (Trainer and Energy) reference
-- NO species, which a nullable column on `card` would model less cleanly.
-- ---------------------------------------------------------------------
CREATE TABLE card_pokemon (
    card_id         VARCHAR(24)     NOT NULL,
    dex_number      SMALLINT UNSIGNED   NOT NULL,
    PRIMARY KEY (card_id, dex_number),
    CONSTRAINT fk_cp_card    FOREIGN KEY (card_id)    REFERENCES card(card_id),
    CONSTRAINT fk_cp_pokemon FOREIGN KEY (dex_number) REFERENCES pokemon(dex_number)
) ENGINE=InnoDB;
-- PK (card_id, dex_number) serves lookups by card; InnoDB adds an index on
-- dex_number for the second FK, which also serves lookups by species.


-- ---------------------------------------------------------------------
-- printing : one sellable variant of a card. ~11,000-13,000 rows.
--
-- The same card is sold as Normal, Holofoil, Reverse Holofoil, and these
-- trade at very different prices, so the price history hangs off the
-- printing, not the card.
--
-- (product_id, printing_name) is the natural key on the price side: the
-- TCGCSV price feed identifies every row by exactly that pair. It is
-- declared UNIQUE, but printing_id (a 4-byte surrogate) is the PRIMARY KEY.
--
-- This is a deliberate PHYSICAL design choice. price_history has ~2M rows
-- and is clustered on its own primary key, which begins with the printing
-- reference. Using the natural key there would put INT + VARCHAR(32) (up to
-- 36 bytes) into every price row AND into every secondary index on that
-- table, instead of 4 bytes. The surrogate key keeps the largest table and
-- all of its indexes small, which is the difference measured in Section F.
--
-- card_id is NULLABLE: a TCGplayer product that cannot be matched to a
-- catalogue card is still loaded, so that match coverage can be measured
-- and reported rather than silently dropped.
-- ---------------------------------------------------------------------
CREATE TABLE printing (
    printing_id     INT UNSIGNED    NOT NULL AUTO_INCREMENT,
    card_id         VARCHAR(24)         NULL,
    product_id      INT UNSIGNED    NOT NULL,
    printing_name   VARCHAR(32)     NOT NULL,
    PRIMARY KEY (printing_id),
    UNIQUE KEY uq_printing_product (product_id, printing_name),
    CONSTRAINT fk_printing_card FOREIGN KEY (card_id) REFERENCES card(card_id)
) ENGINE=InnoDB;


-- ---------------------------------------------------------------------
-- price_history : one printing's TCGplayer prices on one day.
-- THE LARGE TABLE -- ~2 million rows over 180 days.
--
-- Source fields (TCGCSV mirror of the TCGplayer pricing API):
--   lowPrice, midPrice, highPrice, marketPrice, directLowPrice
-- market_price is the headline "what it actually sells for" figure and is
-- NULLABLE in the source (no recent sales -> no market price).
--
-- NOTE on scope vs. the proposal: the proposal assumed a per-condition
-- price (Near Mint, Lightly Played, ...) and a daily sales volume. The
-- TCGplayer daily feed publishes neither, so card_condition and volume are
-- dropped and the key becomes (printing_id, price_date). This is documented
-- in the report; it makes the table narrower and the key cleaner.
--
-- PRIMARY KEY (printing_id, price_date) -- the central physical decision:
-- InnoDB clusters the table on its primary key, so all ~180 daily rows for
-- one printing sit physically adjacent. The single most common application
-- action ("show me this card's price history") therefore becomes one
-- contiguous range scan of the clustered index with no secondary lookup.
--
-- The cost of that choice is that date-first access ("compare every card
-- between two dates") has no useful leading key column and must scan.
-- Sections E/F measure exactly this trade-off and test the alternatives.
-- ---------------------------------------------------------------------
CREATE TABLE price_history (
    printing_id     INT UNSIGNED    NOT NULL,
    price_date      DATE            NOT NULL,
    low_price       DECIMAL(10,2)       NULL,
    mid_price       DECIMAL(10,2)       NULL,
    high_price      DECIMAL(10,2)       NULL,
    market_price    DECIMAL(10,2)       NULL,
    direct_low_price DECIMAL(10,2)      NULL,
    PRIMARY KEY (printing_id, price_date),
    CONSTRAINT fk_price_printing FOREIGN KEY (printing_id)
        REFERENCES printing(printing_id)
) ENGINE=InnoDB;
-- No separate index is created for this foreign key: printing_id is the
-- leftmost column of the primary key, so the clustered index already
-- satisfies InnoDB's requirement. Worth noting in the report -- a naive
-- design would have added a redundant index on printing_id here.


-- ---------------------------------------------------------------------
-- graded_sale : professionally graded sale prices for a card.
--
-- Scope is deliberately small. The PokemonPriceTracker free tier allows
-- 100 credits/day, which covers graded data for a few dozen cards, so this
-- table holds the highest-value cards only. The report states the coverage
-- honestly rather than implying full coverage.
--
-- grade is DECIMAL(3,1) because half grades exist (PSA 8.5, BGS 9.5).
-- ---------------------------------------------------------------------
CREATE TABLE graded_sale (
    card_id         VARCHAR(24)     NOT NULL,
    grader          VARCHAR(8)      NOT NULL,          -- PSA / CGC / BGS / SGC
    grade           DECIMAL(3,1)    NOT NULL,
    sale_date       DATE            NOT NULL,
    avg_price       DECIMAL(10,2)       NULL,
    sale_count      INT UNSIGNED        NULL,
    PRIMARY KEY (card_id, grader, grade, sale_date),
    CONSTRAINT fk_graded_card FOREIGN KEY (card_id) REFERENCES card(card_id)
) ENGINE=InnoDB;


-- ---------------------------------------------------------------------
-- Baseline physical design, for the record (see sql/02_baseline_check.sql)
-- ---------------------------------------------------------------------
SELECT table_name, index_name, seq_in_index, column_name, index_type
FROM information_schema.statistics
WHERE table_schema = 'pokemon_tcg'
ORDER BY table_name, index_name, seq_in_index;
