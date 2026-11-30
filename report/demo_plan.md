# Demo plan — Tuesday, December 1, 2026

Maps one-to-one onto the eight items in §11 of the course guidelines.
Target: 10–12 minutes of demo, the rest questions.

**Before the room:** MySQL running, database loaded, `streamlit run
app/streamlit_app.py` already open, a terminal in the project root, and
`results/experiments_summary.md` open in a second window. Experiment indexes
dropped (baseline state) so E2 can be run live.

---

## A. Data acquisition  (≈2 min)

Show the pipeline, not the code line by line.

> "Three public sources, no paid API. The catalogue comes from the Pokémon TCG
> API's open data set — 42 English sets since October 2021, 6,527 cards with
> rarity, printed number and illustrator. Species attributes come from PokéAPI.
> The price history is the part that matters: TCGCSV publishes an immutable
> daily archive of TCGplayer's pricing feed, so I downloaded 180 consecutive
> days — about 44,600 Pokémon price rows per day, 8 million rows in total —
> and the project's scope filter reduces that to roughly 2 million."

```bash
ls data/raw/prices | wc -l          # 180 daily files
head -3 data/raw/prices/2026-11-28.csv
```

**Say the deviation out loud before being asked.** The proposal named
PokemonPriceTracker as the price source; its free tier caps history at 3 days
and 100 credits/day, which is a few hundred rows — not enough for any index
analysis. So the history moved to TCGCSV, which mirrors the same upstream
(TCGplayer) with real daily history. PokemonPriceTracker is still used, within
free limits, for graded prices, which TCGplayer does not publish.

**Then show the hard part — integrating two sources with no shared key:**

```bash
cat results/05_match_report.txt
```

> "The two sides share no identifier. TCGplayer calls a set a 'group' and names
> it `SV: Scarlet & Violet 151`; the catalogue calls it `151`. So sets are
> matched by name and cards by printed number, with the card name as a
> tie-breaker. Three things went wrong and the report shows all three:
> `Pokémon GO` failed because stripping non-ASCII turned the accent into
> nothing; stripping everything before a colon collapsed
> `Celebrations: Classic Collection` and `30th Celebration: Classic Collection`
> onto the same string, which assigned two sets to one group — that one would
> have silently attached prices to the wrong cards; and four sets genuinely
> differ in name across sources and needed a manual mapping. End state: 42 of
> 42 sets mapped, 99.8% of catalogue cards covered."

## B. Database  (≈2 min)

```sql
USE pokemon_tcg;  SHOW TABLES;
SELECT table_name, table_rows,
       ROUND(data_length/1024/1024,1) AS data_mb,
       ROUND(index_length/1024/1024,1) AS index_mb
FROM information_schema.tables WHERE table_schema='pokemon_tcg'
ORDER BY data_length DESC;
```

Seven tables. Walk the shape in one sentence: `card_set → card → printing →
price_history`, with `card_pokemon` bridging to PokéAPI and `graded_sale`
hanging off `card`.

Have these three design decisions ready, they are the likely questions:

1. **Why does price history hang off `printing`, not `card`?** The same card
   sells as Normal, Holofoil and Reverse Holofoil at very different prices.
2. **Why a surrogate `printing_id` when `(product_id, printing_name)` is the
   natural key?** Because `price_history` is clustered on a key that begins
   with the printing reference. The natural key would put up to 36 bytes into
   every one of 2M rows *and* into every secondary index on that table,
   instead of 4. It is a physical decision, and E2 measures the difference.
3. **Why keep `card_pokemon` when it is 1:0..1 in practice?** The source models
   it as an array, and within this scope no card references more than one
   species — I measured it. The junction table stays faithful to the source and
   stays correct if the scope widens to older TAG TEAM cards; 1,055 Trainer and
   Energy cards reference no species at all, which a nullable column would
   model less cleanly. **Do not claim it is M:N — say what the data shows.**

## C. Query workload  (≈2 min)

Drive this from the Streamlit app — five screens, one per implemented query —
stating the question first:

* **Card lookup** — "what is this card worth and how has it moved?" (Q1)
* **Top movers** — "what is hot in the last 30 days?" (Q2)
* **Pokémon** — "which species carry the most value?" (Q3; joins both sources)
* **Artists** — "whose illustrations hold value?" (Q4)
* **Budget finder** — "what can I afford for \$20?" (Q5)

Q6 (grading premium) has no screen, and say why in one sentence before anyone
asks: `graded_sale` is modelled and its query is written, but TCGplayer does
not publish graded prices at all and the only free alternative allows 100
credits/day over a 3-day window — a few dozen cards. It is declared as a
limitation rather than reported as a result.

On each screen open **"SQL and execution plan"** so it is visible that the
numbers come from a live query, not a hard-coded result.

## D. Physical-design experiment  (≈3 min — this is the centrepiece)

Run E2 live, in the terminal, on the 2M-row table:

```bash
python3 src/07_run_experiments.py --only E2
```

Narrate while it runs:

> "Q2 compares every card between two dates. The clustered key is
> `(printing_id, price_date)` — printing first — which is exactly right for
> Q1, one card over time, and exactly wrong here, because the filter is on a
> date across all printings. So the baseline has to scan. Then four
> alternatives separate three different effects: whether indexing the filtered
> column helps at all; whether adding `market_price` as a second column lets
> the `>= 1.00` predicate be evaluated inside the index and makes it covering —
> remembering that InnoDB appends the primary key to every secondary index;
> and whether putting `market_price` *first* breaks the plan, because then the
> equality on `price_date` can no longer use the leading column. The last row
> builds both indexes and shows which one the optimizer actually picks."

Then read the comparison table off `results/experiments_summary.md`: median
time, access method, whether a sort happened, and rows actually touched from
the handler counters.

**Be honest about measurement:** these are warm-cache numbers, because
InnoDB's buffer pool cannot be flushed without restarting the server. That
understates indexes whose benefit is saved I/O, which is why rows-touched and
access method are reported next to the timings.

## E. Query processing  (≈2 min)

Pick **two contrasting** queries rather than one:

* **Q1** — `ORDER BY price_date` costs nothing: the clustered index already
  stores the rows in that order, so the plan shows no sort at all.
* **Q4** — `ORDER BY AVG(market_price)` cannot be served by any index, because
  the sort key does not exist until aggregation finishes. The plan shows an
  explicit sort, and if the grouped set exceeds `sort_buffer_size` it spills to
  disk — the external-sort case from class.

That contrast is the point: "add an index" is not the answer to every sort.

Optionally show E3's selectivity sweep: same query, same index, budget from
\$0.25 to \$1000, and the plan flips from index access to a full scan
somewhere in between. Cost-based, not text-based.

## F. NoSQL

Not included. As a solo project the guidelines make NoSQL optional and allow
deeper MySQL physical-design analysis instead, which is where the effort went
(five experiments, including composite column order and a selectivity sweep).
Say this in one sentence; do not apologise for it.

## G. Team understanding

Solo project — be ready on any part. Most likely questions and short answers:

* *"Why is `number` a VARCHAR?"* It is a printed label, not a quantity:
  `TG05`, `SV001`, `006/165`. Arithmetic on it is meaningless.
* *"Why `ENUM` for `supertype`?"* Exactly three values, one byte instead of a
  VARCHAR, and it rejects bad data at insert time.
* *"Is `(set_id, number)` unique?"* No — four reprint sets reuse printed
  numbers, which is why `card_id` from the source stays the primary key, and
  why the product matcher needs the card name as a tie-breaker.
* *"Why no index on `price_history.printing_id` for the foreign key?"* It is
  the leftmost column of the primary key, so the clustered index already
  satisfies InnoDB. A naive design would have added a redundant one.
* *"How big is the database?"* Quote the `information_schema` figures from B,
  and note how much of it is index versus data.
* *"Why is `graded_sale` empty?"* Designed, not populated: TCGplayer publishes
  no graded prices, and the only free source caps at 100 credits/day over 3
  days. The schema and the query are there; the data source is not. Better to
  declare that than to report a grading premium computed from forty cards.
* *"Could you support per-condition prices?"* Only with a different source —
  the TCGplayer daily feed publishes no condition breakdown and no volume.
  That is why the proposal's `card_condition` and `volume` columns are gone.

## H. Demo readiness

Everything above must run before class, not during it. Dry-run the whole demo
once end to end, with the app already open and the experiment indexes dropped.

**Dry-run checklist**

- [ ] `mysql -u root -p -e "SELECT COUNT(*) FROM pokemon_tcg.price_history"` returns ~2M
- [ ] `streamlit run app/streamlit_app.py` — all five tabs render, no stack traces
- [ ] every tab's "SQL and execution plan" → EXPLAIN button works
- [ ] `python3 src/07_run_experiments.py --only E2` completes and writes the summary
- [ ] `results/05_match_report.txt` and `results/experiments_summary.md` open and readable
- [ ] experiment indexes dropped afterwards (the script does this on exit)
- [ ] laptop charged, terminal font large enough to read from the back
