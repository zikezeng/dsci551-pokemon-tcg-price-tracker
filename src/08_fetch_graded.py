#!/usr/bin/env python3
"""
DSCI 551 Project - Step 08: Graded sale prices (PokemonPriceTracker).

Source : https://www.pokemonpricetracker.com/api/v2/cards  (Bearer API key)
         graded figures are sourced from eBay sales by the provider
Output : data/raw/graded_sale.csv -> table graded_sale

SCOPE, stated honestly in the report: the free tier allows 100 credits/day
and 60 requests/minute, and each card costs 1-3 credits. So this step covers
only the MOST VALUABLE cards in the database -- the ones where the
grade-or-not decision actually matters -- not the whole catalogue. Q6's
results are conditional on that subset.

The API's graded response shape is not fully documented, so run --probe
FIRST: it fetches one card, prints the raw JSON, and writes it to
results/08_graded_probe.json so the parser can be matched to reality.

Usage:
    export PPT_API_KEY=xxxxx
    python3 src/08_fetch_graded.py --probe
    python3 src/08_fetch_graded.py --limit 40
"""
import argparse, csv, json, os, sys, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW  = os.path.join(ROOT, "data", "raw")
RES  = os.path.join(ROOT, "results")
BASE = "https://www.pokemonpricetracker.com/api/v2/cards"
KEY  = os.environ.get("PPT_API_KEY", "").strip()


def api(params):
    if not KEY:
        sys.exit("Set your key first:   export PPT_API_KEY=your_key_here")
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {KEY}",
        "User-Agent": "DSCI551-student-project/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = json.loads(r.read().decode("utf-8"))
            hdrs = {k: v for k, v in r.headers.items() if k.lower().startswith("x-")}
            return body, hdrs
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        if e.code == 429:
            sys.exit(f"HTTP 429 rate limited. Free tier is 100 credits/day, "
                     f"60 req/min.\n{detail}")
        sys.exit(f"HTTP {e.code}: {detail}")


def top_cards(limit):
    """The cards where grading economics actually matter: highest current price."""
    conn = db.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SET @as_of = (SELECT MAX(price_date) FROM price_history)")
            cur.execute("""
                SELECT c.card_id, c.name, s.name AS set_name, c.number,
                       ROUND(MAX(ph.market_price), 2) AS price_now
                FROM   card c
                JOIN   card_set s ON s.set_id = c.set_id
                JOIN   printing p ON p.card_id = c.card_id
                JOIN   price_history ph ON ph.printing_id = p.printing_id
                                       AND ph.price_date = @as_of
                WHERE  ph.market_price IS NOT NULL
                GROUP BY c.card_id, c.name, s.name, c.number
                ORDER BY price_now DESC
                LIMIT %s""", (limit,))
            return cur.fetchall()
    finally:
        conn.close()


def walk(obj, path=""):
    """Flatten nested JSON so graded fields can be found whatever they are called."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:3]):
            yield from walk(v, f"{path}[{i}]")
    else:
        yield path, obj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="dump one card's raw JSON and stop")
    ap.add_argument("--limit", type=int, default=40, help="how many top cards to fetch")
    ap.add_argument("--sleep", type=float, default=1.2)
    args = ap.parse_args()
    os.makedirs(RAW, exist_ok=True); os.makedirs(RES, exist_ok=True)

    if args.probe:
        body, hdrs = api({"search": "Charizard ex", "limit": 1,
                          "includeGraded": "true", "includeBoth": "true"})
        out = os.path.join(RES, "08_graded_probe.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"headers": hdrs, "body": body}, f, indent=1, ensure_ascii=False)
        print("rate-limit headers:", json.dumps(hdrs, indent=1))
        print(f"\nraw JSON saved to {out}\n")
        print("flattened keys (look for anything graded / psa / population):")
        for k, v in walk(body):
            lk = k.lower()
            mark = "  <<<" if any(t in lk for t in ("grade", "psa", "cgc", "bgs",
                                                    "sgc", "ebay", "pop")) else ""
            print(f"  {k} = {str(v)[:60]}{mark}")
        print("\nPaste this output back so the parser can be finalised.")
        return

    cards = top_cards(args.limit)
    if not cards:
        sys.exit("No priced cards found - load the database first (step 06).")
    print(f"[plan] fetching graded data for the {len(cards)} most valuable cards")

    rows, misses = [], 0
    for i, (card_id, name, set_name, number, price) in enumerate(cards, 1):
        body, hdrs = api({"search": name, "limit": 5, "includeGraded": "true"})
        data = body.get("data") or body.get("results") or []
        if isinstance(data, dict):
            data = [data]
        found = 0
        for item in data:
            # The provider nests graded figures under one of several names; try
            # them all rather than assuming one. --probe shows which is real.
            graded = (item.get("graded") or item.get("gradedPrices")
                      or ((item.get("prices") or {}).get("graded"))
                      or ((item.get("prices") or {}).get("ebay")) or {})
            if not isinstance(graded, dict):
                continue
            for grader, grades in graded.items():
                if not isinstance(grades, dict):
                    continue
                for grade, vals in grades.items():
                    g = str(grade).lower().replace("psa", "").replace("grade", "").strip()
                    try:
                        gnum = float(g)
                    except ValueError:
                        continue
                    if isinstance(vals, dict):
                        avg = vals.get("avg") or vals.get("average") or vals.get("market") or vals.get("price")
                        cnt = vals.get("count") or vals.get("sales") or vals.get("saleCount")
                        date = (vals.get("lastUpdated") or vals.get("date") or "")[:10]
                    else:
                        avg, cnt, date = vals, None, ""
                    if avg in (None, ""):
                        continue
                    rows.append([card_id, str(grader).upper()[:8], gnum,
                                 date or time.strftime("%Y-%m-%d"), avg, cnt or ""])
                    found += 1
        if not found:
            misses += 1
        rem = hdrs.get("X-RateLimit-Daily-Remaining", "?")
        print(f"[{i}/{len(cards)}] {name[:34]:<34} ${price:>8}  "
              f"graded rows: {found:<3} credits left: {rem}")
        time.sleep(args.sleep)

    with open(os.path.join(RAW, "graded_sale.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["card_id", "grader", "grade", "sale_date", "avg_price", "sale_count"])
        w.writerows(rows)
    print(f"\n[done] {len(rows):,} graded observations for "
          f"{len(cards) - misses}/{len(cards)} cards -> data/raw/graded_sale.csv")
    print(f"[note] coverage is {len(cards)} cards only (free-tier credit limit); "
          f"state this in the report")
    print("[next] python3 src/09_load_graded.py")
