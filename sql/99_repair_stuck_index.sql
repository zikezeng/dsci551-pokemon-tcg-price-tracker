-- Repair: remove idx_pr_card, which an earlier version of
-- src/07_run_experiments.py created on printing(card_id).
--
-- Why it got stuck: InnoDB ALREADY maintains an index on printing(card_id) to
-- enforce the foreign key fk_printing_card. Adding idx_pr_card created a
-- duplicate, InnoDB bound the constraint to it, and DROP INDEX then failed
-- with error 1553 ("needed in a foreign key constraint").
--
-- The fix is to detach the constraint, drop the duplicate, and reattach.
USE pokemon_tcg;

SHOW INDEX FROM printing;

ALTER TABLE printing DROP FOREIGN KEY fk_printing_card;
ALTER TABLE printing DROP INDEX idx_pr_card;
ALTER TABLE printing
  ADD CONSTRAINT fk_printing_card FOREIGN KEY (card_id) REFERENCES card(card_id);

SHOW INDEX FROM printing;
