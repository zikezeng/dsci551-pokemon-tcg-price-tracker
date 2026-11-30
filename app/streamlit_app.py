#!/usr/bin/env python3
"""
DSCI 551 Project - user interface.

Pokemon TCG Price Tracker. Every number on every screen comes from a SQL
query against MySQL at request time; nothing is hard-coded or cached from a
file.

Five screens, covering Q1-Q5. Q6 (grading premium) has no screen: `graded_sale`
is modelled in the schema and its query is written in
sql/queries/Q6_grading_premium.sql, but the table is unpopulated because the
only free source of graded prices allows 100 credits/day over a 3-day window.
A screen that could only ever render an empty table would misrepresent the
project, so it is declared as a limitation in the report instead. Each screen can show the exact SQL it ran and run EXPLAIN / EXPLAIN
ANALYZE on it, which is how the query-processing part of the project is
demonstrated live.

Run:  streamlit run app/streamlit_app.py
"""
import os, sys, threading
import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
import db

st.set_page_config(page_title="Pokémon TCG Price Tracker", page_icon="🃏", layout="wide")


# --------------------------------------------------------------- data access
#
# Concurrency note. Streamlit re-runs the whole script on every widget change,
# and a re-run can start while the previous one is still waiting on the
# database. A PyMySQL connection is NOT thread-safe: two script runs sharing
# one connection interleave their packets and the client fails with
# "Packet sequence number wrong - got 1 expected N".
#
# This showed up only on the slower windows (90 and 180 days) of the Top movers
# screen, because a slow query widens the window in which a second run can
# start -- the length of the query was the trigger, not its correctness.
#
# Every database interaction therefore goes through _DB_LOCK, and a connection
# that has already been corrupted is thrown away and rebuilt once.
_DB_LOCK = threading.Lock()


@st.cache_resource
def get_conn():
    return db.connect()


def _reset_conn():
    try:
        get_conn().close()
    except Exception:
        pass
    get_conn.clear()
    return get_conn()


def _exec(fn):
    """Serialise access to the shared connection, and recover from a desync."""
    with _DB_LOCK:
        try:
            conn = get_conn()
            conn.ping(reconnect=True)
            return fn(conn)
        except Exception as e:
            msg = str(e)
            if ("Packet sequence number wrong" in msg
                    or "Lost connection" in msg
                    or "MySQL server has gone away" in msg
                    or "Broken pipe" in msg):
                conn = _reset_conn()
                conn.ping(reconnect=True)
                return fn(conn)
            raise


def run(sql, params=None):
    """Run a query and return a DataFrame. One place, so every screen can
    display exactly what it executed."""
    def _go(conn):
        with conn.cursor() as cur:
            cur.execute("SET @as_of = (SELECT MAX(price_date) FROM price_history)")
            cur.execute(sql, params or ())
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        return pd.DataFrame(rows, columns=cols)
    return _exec(_go)


def explain(sql, params=None, analyze=False):
    kw = "EXPLAIN ANALYZE " if analyze else "EXPLAIN FORMAT=TREE "
    def _go(conn):
        with conn.cursor() as cur:
            cur.execute("SET @as_of = (SELECT MAX(price_date) FROM price_history)")
            cur.execute(kw + sql, params or ())
            return "\n".join(str(r[0]) for r in cur.fetchall())
    return _exec(_go)


def sql_panel(sql, params=None):
    """The demo affordance: show the SQL, and run EXPLAIN on demand."""
    with st.expander("SQL and execution plan"):
        st.code(sql.strip(), language="sql")
        if params:
            st.caption(f"parameters: {params}")
        c1, c2 = st.columns(2)
        if c1.button("EXPLAIN (plan)", key=f"e{hash(sql) % 10**8}"):
            st.code(explain(sql, params), language="text")
        if c2.button("EXPLAIN ANALYZE (actual)", key=f"a{hash(sql) % 10**8}"):
            st.code(explain(sql, params, analyze=True), language="text")


@st.cache_data(ttl=600)
def db_stats():
    return run("""
        SELECT (SELECT COUNT(*) FROM card_set)      AS sets,
               (SELECT COUNT(*) FROM card)          AS cards,
               (SELECT COUNT(*) FROM printing)      AS printings,
               (SELECT COUNT(*) FROM price_history) AS price_rows,
               (SELECT COUNT(*) FROM pokemon)       AS species,
               (SELECT MIN(price_date) FROM price_history) AS first_date,
               (SELECT MAX(price_date) FROM price_history) AS last_date
    """).iloc[0]


@st.cache_data(ttl=600)
def resolve_window(days):
    """Turn "N days ago" into a date that actually exists in price_history.

    Matching `price_date = @as_of - INTERVAL N DAY` exactly is fragile. The
    data covers 2026-06-02..2026-11-28, which is 180 dates spanning 180 days,
    so a 180-day window asks for 2026-06-01 -- one day before the first row --
    and the query silently returns nothing. The same would happen for any
    window landing on a date whose archive was missing.

    So the comparison date is the EARLIEST AVAILABLE date at or after the
    target, and the screen states which dates it actually compared.
    """
    df = run("""
        SELECT (SELECT MAX(price_date) FROM price_history) AS as_of,
               (SELECT MIN(price_date) FROM price_history
                WHERE price_date >= (SELECT MAX(price_date) FROM price_history)
                                     - INTERVAL %s DAY) AS d_then
    """, (int(days),))
    r = df.iloc[0]
    return r["as_of"], r["d_then"]


@st.cache_data(ttl=600)
def distinct_rarities():
    return run("SELECT DISTINCT rarity FROM card WHERE rarity IS NOT NULL "
               "ORDER BY rarity")["rarity"].tolist()


@st.cache_data(ttl=600)
def distinct_sets():
    return run("SELECT set_id, name, release_date FROM card_set "
               "ORDER BY release_date DESC")


# ------------------------------------------------------------------ sidebar
s = db_stats()
st.sidebar.title("🃏 Price Tracker")
st.sidebar.caption("DSCI 551 · Zike Zeng")
st.sidebar.metric("Price rows", f"{s.price_rows:,}")
st.sidebar.write(f"**{s.cards:,}** cards · **{s.printings:,}** printings")
st.sidebar.write(f"**{s.sets}** sets · **{s.species:,}** species")
st.sidebar.write(f"Prices **{s.first_date} → {s.last_date}**")
st.sidebar.info("Every screen queries MySQL live. Open “SQL and execution plan” "
                "on any screen to see the statement and its plan.")

tabs = st.tabs(["Card lookup", "Top movers", "Pokémon", "Artists",
                "Budget finder"])


# =============================================================== Q1
with tabs[0]:
    st.header("Card lookup — price history")
    st.caption("Q1 · What does this card sell for, and how has it moved over 30 / 90 / 180 days?")

    c1, c2 = st.columns([2, 1])
    term = c1.text_input("Card name contains", value="Charizard")
    sets_df = distinct_sets()
    set_choice = c2.selectbox("Set (optional)", ["(any)"] + sets_df["name"].tolist())

    SEARCH = """
        SELECT c.card_id, c.name, s.name AS set_name, c.number, c.rarity, c.artist,
               ROUND(MAX(ph.market_price), 2) AS price_now
        FROM   card c
        JOIN   card_set s ON s.set_id = c.set_id
        LEFT JOIN printing p ON p.card_id = c.card_id
        LEFT JOIN price_history ph ON ph.printing_id = p.printing_id
                                  AND ph.price_date = @as_of
        WHERE  c.name LIKE %s
          AND  (%s = '(any)' OR s.name = %s)
        GROUP BY c.card_id, c.name, s.name, c.number, c.rarity, c.artist
        ORDER BY price_now DESC
        LIMIT 60
    """
    params = (f"%{term}%", set_choice, set_choice)
    hits = run(SEARCH, params)
    st.write(f"{len(hits)} matching cards")
    st.dataframe(hits, use_container_width=True, hide_index=True)
    sql_panel(SEARCH, params)

    if not hits.empty:
        labels = [f"{r['name']} · {r['set_name']} · #{r['number']} · {r['rarity'] or '—'}"
                  for _, r in hits.iterrows()]
        pick = st.selectbox("Show price history for", range(len(labels)),
                            format_func=lambda i: labels[i])
        card_id = hits.iloc[pick]["card_id"]

        TREND = """
            SELECT p.printing_name, ph.price_date, ph.market_price
            FROM   printing p
            JOIN   price_history ph ON ph.printing_id = p.printing_id
            WHERE  p.card_id = %s
              AND  ph.price_date >= @as_of - INTERVAL 180 DAY
            ORDER BY p.printing_name, ph.price_date
        """
        t = run(TREND, (card_id,))
        if t.empty:
            st.warning("No price history for this card.")
        else:
            t["market_price"] = pd.to_numeric(t["market_price"], errors="coerce")
            chart = t.pivot(index="price_date", columns="printing_name",
                            values="market_price")
            st.line_chart(chart, height=320)

            # Resolve each look-back to a date that exists (see resolve_window).
            as_of, d30  = resolve_window(30)
            _,     d90  = resolve_window(90)
            _,     d180 = resolve_window(180)
            SUMMARY = """
                SELECT p.printing_name,
                  MAX(CASE WHEN ph.price_date = %s THEN ph.market_price END) AS now_,
                  MAX(CASE WHEN ph.price_date = %s THEN ph.market_price END) AS d30,
                  MAX(CASE WHEN ph.price_date = %s THEN ph.market_price END) AS d90,
                  MAX(CASE WHEN ph.price_date = %s THEN ph.market_price END) AS d180
                FROM printing p
                JOIN price_history ph ON ph.printing_id = p.printing_id
                WHERE p.card_id = %s
                  AND ph.price_date IN (%s, %s, %s, %s)
                GROUP BY p.printing_name
            """
            sp = (as_of, d30, d90, d180, card_id, as_of, d30, d90, d180)
            sm = run(SUMMARY, sp)
            for c in ("now_", "d30", "d90", "d180"):
                sm[c] = pd.to_numeric(sm[c], errors="coerce")
            sm["30d %"] = ((sm["now_"] - sm["d30"]) / sm["d30"] * 100).round(1)
            sm["90d %"] = ((sm["now_"] - sm["d90"]) / sm["d90"] * 100).round(1)
            sm["180d %"] = ((sm["now_"] - sm["d180"]) / sm["d180"] * 100).round(1)
            st.dataframe(sm.rename(columns={"printing_name": "printing", "now_": "now",
                                            "d30": "30d ago", "d90": "90d ago",
                                            "d180": "180d ago"}),
                         use_container_width=True, hide_index=True)
            st.caption(f"Dates used: now **{as_of}**, 30d **{d30}**, 90d **{d90}**, "
                       f"180d **{d180}** (nearest available on or after each target).")
            sql_panel(SUMMARY, sp)


# =============================================================== Q2
with tabs[1]:
    st.header("Top movers")
    st.caption("Q2 · Which cards and sets gained or lost the most value over the period?")

    c1, c2, c3 = st.columns(3)
    window = c1.selectbox("Window (days)", [7, 30, 90, 180], index=1)
    floor  = c2.number_input("Ignore cards under ($)", value=1.00, step=0.50, min_value=0.0)
    direction = c3.radio("Direction", ["Gainers", "Losers"], horizontal=True)
    order = "DESC" if direction == "Gainers" else "ASC"

    as_of, d_then = resolve_window(window)
    actual_days = (as_of - d_then).days
    if actual_days != window:
        st.caption(f"Comparing **{d_then}** to **{as_of}** — {actual_days} days. "
                   f"The {window}-day target fell outside the loaded range, so the "
                   f"earliest available date is used instead.")
    else:
        st.caption(f"Comparing **{d_then}** to **{as_of}** — {actual_days} days.")

    MOVERS = f"""
        SELECT c.name, s.name AS set_name, c.rarity, p.printing_name,
               ROUND(a.market_price, 2) AS price_then,
               ROUND(b.market_price, 2) AS price_now,
               ROUND(b.market_price - a.market_price, 2) AS abs_change,
               ROUND(100.0 * (b.market_price - a.market_price) / a.market_price, 1) AS pct_change
        FROM   price_history a
        JOIN   price_history b ON b.printing_id = a.printing_id AND b.price_date = %s
        JOIN   printing p ON p.printing_id = a.printing_id
        JOIN   card     c ON c.card_id     = p.card_id
        JOIN   card_set s ON s.set_id      = c.set_id
        WHERE  a.price_date    = %s
          AND  a.market_price >= %s
          AND  b.market_price IS NOT NULL
        ORDER BY pct_change {order}
        LIMIT 25
    """
    p = (as_of, d_then, floor)
    st.dataframe(run(MOVERS, p), use_container_width=True, hide_index=True)
    sql_panel(MOVERS, p)

    st.subheader("Rolled up by set")
    BY_SET = """
        SELECT s.name AS set_name, s.release_date,
               COUNT(*) AS printings,
               ROUND(AVG(a.market_price), 2) AS avg_then,
               ROUND(AVG(b.market_price), 2) AS avg_now,
               ROUND(100.0 * (SUM(b.market_price) - SUM(a.market_price))
                           / SUM(a.market_price), 2) AS pct_change_value
        FROM   price_history a
        JOIN   price_history b ON b.printing_id = a.printing_id AND b.price_date = %s
        JOIN   printing p ON p.printing_id = a.printing_id
        JOIN   card     c ON c.card_id     = p.card_id
        JOIN   card_set s ON s.set_id      = c.set_id
        WHERE  a.price_date = %s
          AND  a.market_price IS NOT NULL AND b.market_price IS NOT NULL
        GROUP BY s.set_id, s.name, s.release_date
        HAVING printings >= 50
        ORDER BY pct_change_value DESC
    """
    st.dataframe(run(BY_SET, (as_of, d_then)), use_container_width=True, hide_index=True)
    sql_panel(BY_SET, (as_of, d_then))


# =============================================================== Q3
with tabs[2]:
    st.header("Most valuable Pokémon")
    st.caption("Q3 · Which species carry the most valuable cards? Joins PokéAPI data to TCGplayer prices.")

    min_cards = st.slider("Minimum cards in scope", 1, 20, 3)
    POKE = """
        SELECT pk.dex_number, pk.name AS pokemon, pk.primary_type, pk.generation,
               COUNT(DISTINCT c.card_id) AS cards,
               ROUND(MAX(ph.market_price), 2) AS most_expensive,
               ROUND(AVG(ph.market_price), 2) AS avg_printing_price
        FROM   pokemon pk
        JOIN   card_pokemon  cp ON cp.dex_number  = pk.dex_number
        JOIN   card          c  ON c.card_id      = cp.card_id
        JOIN   printing      p  ON p.card_id      = c.card_id
        JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
        WHERE  ph.market_price IS NOT NULL
        GROUP BY pk.dex_number, pk.name, pk.primary_type, pk.generation
        HAVING cards >= %s
        ORDER BY most_expensive DESC
        LIMIT 25
    """
    st.dataframe(run(POKE, (min_cards,)), use_container_width=True, hide_index=True)
    sql_panel(POKE, (min_cards,))

    st.subheader("Average card value by Pokémon type")
    BY_TYPE = """
        SELECT pk.primary_type,
               COUNT(DISTINCT pk.dex_number) AS species,
               COUNT(DISTINCT c.card_id)     AS cards,
               ROUND(AVG(ph.market_price), 2) AS avg_price,
               ROUND(MAX(ph.market_price), 2) AS max_price
        FROM   pokemon pk
        JOIN   card_pokemon  cp ON cp.dex_number  = pk.dex_number
        JOIN   card          c  ON c.card_id      = cp.card_id
        JOIN   printing      p  ON p.card_id      = c.card_id
        JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
        WHERE  ph.market_price IS NOT NULL AND pk.primary_type IS NOT NULL
        GROUP BY pk.primary_type
        ORDER BY avg_price DESC
    """
    bt = run(BY_TYPE)
    bt["avg_price"] = pd.to_numeric(bt["avg_price"], errors="coerce")
    st.bar_chart(bt.set_index("primary_type")["avg_price"], height=300)
    sql_panel(BY_TYPE)


# =============================================================== Q4
with tabs[3]:
    st.header("Artist leaderboard")
    st.caption("Q4 · Whose illustrations hold the most value? ORDER BY an aggregate — no index can provide this order.")

    min_c = st.slider("Minimum cards by the artist", 1, 50, 10)
    ART = """
        SELECT c.artist,
               COUNT(DISTINCT c.card_id) AS cards,
               COUNT(DISTINCT c.set_id)  AS sets_worked_on,
               ROUND(AVG(ph.market_price), 2) AS avg_price,
               ROUND(MAX(ph.market_price), 2) AS most_expensive
        FROM   card c
        JOIN   printing p ON p.card_id = c.card_id
        JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
        WHERE  c.artist IS NOT NULL AND ph.market_price IS NOT NULL
        GROUP BY c.artist
        HAVING cards >= %s
        ORDER BY avg_price DESC
        LIMIT 20
    """
    arts = run(ART, (min_c,))
    st.dataframe(arts, use_container_width=True, hide_index=True)
    sql_panel(ART, (min_c,))

    if not arts.empty:
        who = st.selectbox("Show this artist's most valuable cards", arts["artist"].tolist())
        ONE = """
            SELECT c.name AS card_name, s.name AS set_name, c.rarity,
                   p.printing_name, ROUND(ph.market_price, 2) AS price_now
            FROM   card c
            JOIN   card_set s ON s.set_id = c.set_id
            JOIN   printing p ON p.card_id = c.card_id
            JOIN   price_history ph ON ph.printing_id = p.printing_id AND ph.price_date = @as_of
            WHERE  c.artist = %s AND ph.market_price IS NOT NULL
            ORDER BY ph.market_price DESC
            LIMIT 20
        """
        st.dataframe(run(ONE, (who,)), use_container_width=True, hide_index=True)
        sql_panel(ONE, (who,))


# =============================================================== Q5
with tabs[4]:
    st.header("Budget finder")
    st.caption("Q5 · What can I afford right now? Sweeping the budget sweeps predicate selectivity — "
               "try $0.25 vs $1000 and compare the plans.")

    c1, c2 = st.columns(2)
    budget = c1.number_input("Budget ($)", value=20.00, step=1.00, min_value=0.01)
    rarity = c2.selectbox("Rarity", ["(any)"] + distinct_rarities())

    BUDGET = """
        SELECT c.name AS card_name, s.name AS set_name, c.rarity, c.artist,
               p.printing_name, ROUND(ph.market_price, 2) AS price_now
        FROM   price_history ph
        JOIN   printing p ON p.printing_id = ph.printing_id
        JOIN   card     c ON c.card_id     = p.card_id
        JOIN   card_set s ON s.set_id      = c.set_id
        WHERE  ph.price_date    = @as_of
          AND  ph.market_price <= %s
          AND  ph.market_price IS NOT NULL
          AND  (%s = '(any)' OR c.rarity = %s)
        ORDER BY ph.market_price DESC
        LIMIT 50
    """
    p = (budget, rarity, rarity)
    st.dataframe(run(BUDGET, p), use_container_width=True, hide_index=True)
    sql_panel(BUDGET, p)

    COUNT = """
        SELECT COUNT(*) AS printings_at_or_under_budget,
               (SELECT COUNT(*) FROM price_history WHERE price_date = @as_of) AS printings_priced_today
        FROM   price_history
        WHERE  price_date = @as_of AND market_price <= %s
    """
    cnt = run(COUNT, (budget,)).iloc[0]
    tot = int(cnt.printings_priced_today) or 1
    sel = int(cnt.printings_at_or_under_budget)
    st.metric("Predicate selectivity at this budget",
              f"{100.0 * sel / tot:.1f}%",
              help=f"{sel:,} of {tot:,} printings priced today fall at or under ${budget:,.2f}. "
                   f"This is the number the optimizer estimates when deciding whether "
                   f"to use an index or scan the table.")
    sql_panel(COUNT, (budget,))
