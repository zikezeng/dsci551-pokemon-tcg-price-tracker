# Physical-design experiments

MySQL `8.4.13` - price_history **2,145,792 rows** over 180 dates (2026-06-02 to 2026-11-28) - innodb_buffer_pool_size 134 MB, sort_buffer_size 262 KB

All timings are the **median of 5 warm-cache runs** after a discarded warm-up. InnoDB's buffer pool cannot be flushed without restarting the server, so wall-clock time understates indexes whose benefit is saved physical I/O; plan-level evidence (access method, rows touched via handler counters, presence of a sort) is reported alongside.


## E1 - Q1 price trend: when does the clustered key provide the order for free?

**Application question:** What is one card's price history over 180 days?

price_history is clustered on (printing_id, price_date), so within one printing the rows are already stored in date order. The question is when a query can actually USE that.

Two shapes of the same user action are compared under the SAME physical design, so ordering is the only variable. The first sorts by printing_name -- a column of the JOINED table -- before price_date; no index on price_history can supply that order, so MySQL must sort. The second scopes to one printing and orders only by price_date, which is precisely the clustered key's own order, so the sort should disappear entirely.

This experiment also records a negative result worth reporting: an earlier version of it tried to add INDEX(printing.card_id) as a second design. That index already exists -- InnoDB creates and maintains one on every foreign-key column to enforce the constraint -- so 'adding' it was a no-op that measured only noise, and it could not even be dropped afterwards (error 1553, needed in a foreign key constraint). The lesson is that the baseline already contains more indexes than the DDL appears to declare.

| physical design | median ms | rows out | full scan | index used | covering | sort | rows touched | sorted rows | tmp on disk |
|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|
| ORDER BY printing_name, price_date (joined column first) | 3.6 | 180 | no | yes | no | yes | 181 | 180 | 0 |
| ORDER BY price_date only, one printing (clustered order) | 3.4 | 180 | no | yes | no | no | 180 | 0 | 0 |


## E2 - Q2 top movers: composite index column ORDER on the 2M-row table

**Application question:** Which cards moved most in the last 30 days?

The central experiment. The clustered key begins with printing_id, which is the wrong leading column for a query that filters on a DATE across all printings, so the baseline must scan. Four alternatives then separate three distinct effects: (a) does an index on the filtered column help at all; (b) does adding market_price as a second column let the predicate market_price >= 1.00 be evaluated in the index, and does the index become covering, given that InnoDB appends the primary key (printing_id, price_date) to every secondary index; (c) does putting market_price FIRST ruin the plan, because the equality predicate on price_date then cannot use the leading column. With both indexes present, the last design shows which one the optimizer actually prefers when it is free to choose.

| physical design | median ms | rows out | full scan | index used | covering | sort | rows touched | sorted rows | tmp on disk |
|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|
| baseline (PK only) | 93.8 | 25 | no | yes | no | yes | 17,552 | 25 | 0 |
| + INDEX(price_date) | 66.3 | 25 | no | yes | no | yes | 12,146 | 25 | 0 |
| + INDEX(price_date, market_price) | 23.3 | 25 | no | yes | yes | yes | 3,391 | 25 | 0 |
| + INDEX(market_price, price_date) | 93.2 | 25 | no | yes | no | yes | 17,510 | 25 | 0 |
| + both date and market first | 23.1 | 25 | no | yes | yes | yes | 3,391 | 25 | 0 |


## E3 - Q5 budget finder: at what selectivity does MySQL abandon the index?

**Application question:** Which cards can I afford within a budget, cheapest first?

Prices are heavily skewed, so sweeping the budget from $0.25 to $1000 sweeps predicate selectivity from very low to nearly 100% WITHOUT changing the query shape or the available indexes. This isolates selectivity as the only variable and shows the crossover point where the optimizer decides that a range scan plus clustered-index lookups costs more than simply scanning the table. It is the project's direct evidence that plan choice is driven by estimated cost, not by query text.

| physical design | median ms | rows out | full scan | index used | covering | sort | rows touched | sorted rows | tmp on disk |
|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|
| baseline (PK only) @ budget $0.25 | 77.3 | 50 | no | yes | no | yes | 17,510 | 50 | 0 |
| baseline (PK only) @ budget $1.0 | 90.9 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| baseline (PK only) @ budget $5.0 | 92.5 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| baseline (PK only) @ budget $20.0 | 92.8 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| baseline (PK only) @ budget $100.0 | 77.8 | 50 | no | yes | no | yes | 12,349 | 50 | 0 |
| baseline (PK only) @ budget $1000.0 | 93.0 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| + INDEX(price_date, market_price) @ budget $0.25 | 1.4 | 50 | no | yes | yes | no | 143 | 0 | 0 |
| + INDEX(price_date, market_price) @ budget $1.0 | 92.4 | 50 | no | yes | no | yes | 17,510 | 50 | 0 |
| + INDEX(price_date, market_price) @ budget $5.0 | 90.2 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| + INDEX(price_date, market_price) @ budget $20.0 | 98.7 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| + INDEX(price_date, market_price) @ budget $100.0 | 99.5 | 50 | no | yes | no | yes | 17,552 | 50 | 0 |
| + INDEX(price_date, market_price) @ budget $1000.0 | 89.3 | 50 | no | yes | no | yes | 17,510 | 50 | 0 |


## E4 - Q4 artist leaderboard: a sort an index cannot provide

**Application question:** Which illustrators' cards are worth the most on average?

ORDER BY AVG(market_price) sorts on a value that does not exist until aggregation is complete, so no index can supply the order: an explicit sort is unavoidable. Contrast with E1, where ORDER BY price_date is free. An index on card.artist can still help the GROUPING, so the experiment separates 'index helps the group-by' from 'index helps the order-by'. Sort buffer behaviour is recorded as well: if the grouped set exceeds sort_buffer_size MySQL spills to disk, which is the external-sort case from class.

| physical design | median ms | rows out | full scan | index used | covering | sort | rows touched | sorted rows | tmp on disk |
|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|
| baseline (PK only) | 58.1 | 20 | no | yes | yes | yes | 14,950 | 5,233 | 0 |
| + INDEX(card.artist) | 53.0 | 20 | no | yes | yes | yes | 14,949 | 143 | 0 |
| + artist and date indexes | 44.2 | 20 | no | yes | yes | yes | 14,949 | 143 | 0 |


## E5 - Q3 five-table join: join order and algorithm across a 1k -> 2M size gap

**Application question:** Which Pokemon carry the most valuable cards?

Relation sizes span pokemon (~1k), card_pokemon (~5.5k), card (~6.5k), printing (~12k) and price_history (~2.1M). Every join column except the date filter is already indexed -- the primary keys and the indexes InnoDB maintains for the foreign keys cover them -- so the only physical variable left is how the optimizer can reach the fact table. The interesting questions are which relation it drives the join from, whether it uses indexed nested-loop joins or builds hash joins, and whether giving it a date index changes the join order rather than just the access method.

| physical design | median ms | rows out | full scan | index used | covering | sort | rows touched | sorted rows | tmp on disk |
|---|---:|---:|:--:|:--:|:--:|:--:|---:|---:|---:|
| baseline (PK + FK indexes only) | 75.6 | 25 | no | yes | yes | yes | 15,784 | 1,839 | 0 |
| + INDEX(price_date) | 83.5 | 25 | no | yes | yes | yes | 15,784 | 1,839 | 0 |
| + INDEX(price_date, market_price) | 97.2 | 25 | no | yes | yes | yes | 21,285 | 10,099 | 0 |

