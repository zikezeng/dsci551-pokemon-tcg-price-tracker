#!/usr/bin/env python3
"""
DSCI 551 Project - Step 05: Join the price side to the catalogue side, and
build the final load files.

The problem this step solves
----------------------------
The two sources have no shared identifier:
  * catalogue side (Pokemon TCG API): set_id 'sv3pt5', card_id 'sv3pt5-6',
    number '6', name 'Charizard ex'
  * price side (TCGplayer / TCGCSV): groupId 23237, productId 517724,
    name 'Charizard ex - 006/165', Number '006/165'
So the pipeline matches sets to groups by name, then cards to products by
(set, printed number) with the card name as tie-breaker. Every unmatched or
ambiguous case is written to a report instead of being silently dropped.

Inputs  : data/raw/tcg_groups.csv, data/raw/tcg_products.csv
          data/raw/prices/*.csv
          data/processed/card_set.csv, card.csv
Outputs : data/processed/card_set_with_group.csv   (adds tcg_group_id)
          data/processed/printing.csv              (printing_id, card_id, product_id, printing_name)
          data/processed/price_history.csv         (printing_id, price_date, 5 prices)
          results/05_match_report.txt              (coverage, misses, ambiguity)

Manual overrides: config/set_group_overrides.json maps set_id -> group_id for
any set the name matcher cannot resolve. Edit it and re-run; it is cheap.
"""
import collections, csv, glob, json, os, re, sys, unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW  = os.path.join(ROOT, "data", "raw")
PROC = os.path.join(ROOT, "data", "processed")
RES  = os.path.join(ROOT, "results")
OVERRIDES = os.path.join(ROOT, "config", "set_group_overrides.json")

csv.field_size_limit(10 ** 7)


# ---------------------------------------------------------------- normalising
def fold(s):
    """Strip accents to ASCII so 'Pokemon' with an accent matches 'Pokemon'.

    Dropping non-ASCII characters instead would turn 'Pokemon GO' (accented)
    into 'pokmongo' and silently fail to match TCGplayer's 'Pokemon GO'.
    """
    return "".join(c for c in unicodedata.normalize("NFKD", s or "")
                   if not unicodedata.combining(c))


SET_CODE = re.compile(r"^[A-Za-z]{1,6}\d{0,3}:\s")


def _alnum(s):
    return re.sub(r"[^a-z0-9]", "", fold(s).replace("&", "and").lower())


def norm_set_full(s):
    """Compare the WHOLE group/set name: 'Celebrations: Classic Collection'."""
    return _alnum(s)


def norm_set_stripped(s):
    """Drop a leading TCGplayer set CODE only: 'SWSH12: Silver Tempest' ->
    'silvertempest'.

    The code prefix must look like a code (1-6 letters, optional digits, colon).
    Stripping everything before any ': ' unconditionally is wrong: it collapses
    'Celebrations: Classic Collection' and '30th Celebration: Classic
    Collection' onto the same string, which silently assigns two different sets
    to one TCGplayer group. Matching is therefore done in two passes -- exact
    full name first, code-stripped name only as a fallback.
    """
    s = fold(s).strip()
    return _alnum(s.split(": ", 1)[1]) if SET_CODE.match(s) else _alnum(s)


def norm_number(n):
    """'006/165' -> '6';  'TG05/TG30' -> 'tg5';  'SV001' -> 'sv1';  '6' -> '6'

    The printed number is a label, not an integer: it may carry a set-size
    denominator, a letter prefix, and leading zeros. Comparing requires all
    three to be normalised away.
    """
    n = fold(n).strip()
    if "/" in n:
        n = n.split("/")[0]
    n = re.sub(r"[^A-Za-z0-9]", "", n).lower()
    m = re.match(r"^([a-z]*)0*(\d+)$", n)
    return f"{m.group(1)}{m.group(2)}" if m else n


def norm_name(s):
    """'Charizard ex - 006/165' -> 'charizardex'; strips trailing number and
    TCGplayer's parenthetical variant hints."""
    s = fold(s).strip()
    s = re.sub(r"\s+-\s+[A-Za-z0-9/]+$", "", s)        # ' - 006/165'
    s = re.sub(r"\([^)]*\)", "", s)                     # '(Reverse Holo)'
    s = s.replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def read_csv(path, required=True):
    if not os.path.exists(path):
        if required:
            sys.exit(f"[error] missing input: {path}\n        run the earlier steps first.")
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------------- main
def main():
    os.makedirs(PROC, exist_ok=True)
    os.makedirs(RES, exist_ok=True)
    rep = []

    def say(line=""):
        print(line)
        rep.append(line)

    groups   = read_csv(os.path.join(RAW, "tcg_groups.csv"))
    products = read_csv(os.path.join(RAW, "tcg_products.csv"))
    sets     = read_csv(os.path.join(PROC, "card_set.csv"))
    cards    = read_csv(os.path.join(PROC, "card.csv"))

    say("=" * 72)
    say("STEP 05 MATCH REPORT")
    say("=" * 72)
    say(f"inputs: {len(sets)} catalogue sets, {len(cards):,} cards, "
        f"{len(groups)} TCGplayer groups, {len(products):,} TCGplayer card products")
    say()

    # ---------------- 1. set  <->  group -------------------------------
    overrides = {}
    if os.path.exists(OVERRIDES):
        overrides = {k: str(v) for k, v in
                     json.load(open(OVERRIDES, encoding="utf-8")).items()
                     if not k.startswith("_")}
        say(f"[overrides] loaded {len(overrides)} manual set->group mappings")

    by_full, by_stripped = collections.defaultdict(list), collections.defaultdict(list)
    for g in groups:
        by_full[norm_set_full(g["name"])].append(g)
        by_stripped[norm_set_stripped(g["name"])].append(g)

    set_to_group, unmatched_sets, ambiguous_sets = {}, [], []
    method = collections.Counter()
    for s in sets:
        sid = s["set_id"]
        if sid in overrides:
            set_to_group[sid] = overrides[sid]
            method["manual override"] += 1
            continue
        cand = by_full.get(norm_set_full(s["name"]), [])
        if len(cand) == 1:
            set_to_group[sid] = str(cand[0]["group_id"])
            method["exact name"] += 1
            continue
        cand2 = by_stripped.get(norm_set_stripped(s["name"]), [])
        if len(cand2) == 1:
            set_to_group[sid] = str(cand2[0]["group_id"])
            method["set code stripped"] += 1
            continue
        if cand2:
            ambiguous_sets.append((s, cand2))
        else:
            unmatched_sets.append(s)

    say(f"[sets] matched {len(set_to_group)}/{len(sets)} sets to a TCGplayer group")
    for m, n in method.most_common():
        say(f"[sets]   {n:>3} by {m}")

    # A TCGplayer group must not be claimed by two different sets: that would
    # attribute one group's prices to the wrong cards.
    clash = {g: s_ for g, s_ in
             ((g, [k for k, v in set_to_group.items() if v == g])
              for g in set(set_to_group.values())) if len(s_) > 1}
    if clash:
        say(f"[sets] ERROR: {len(clash)} TCGplayer group(s) claimed by more than one set:")
        for g, sids in clash.items():
            gname = next((x["name"] for x in groups if str(x["group_id"]) == g), "?")
            say(f"    group {g} {gname!r} <- {sids}")
        say("[sets] fix config/set_group_overrides.json before loading; prices "
            "would otherwise be attached to the wrong cards.")
    else:
        say("[sets] no TCGplayer group is claimed by more than one set")
    if ambiguous_sets:
        say(f"[sets] AMBIGUOUS ({len(ambiguous_sets)}) - add the right group_id to "
            f"config/set_group_overrides.json:")
        for s, cand in ambiguous_sets:
            say(f"    {s['set_id']:<12} {s['name']}")
            for g in cand:
                say(f"        candidate group_id={g['group_id']} {g['name']!r} ({g['published_on']})")
    if unmatched_sets:
        say(f"[sets] UNMATCHED ({len(unmatched_sets)}) - no TCGplayer group with a "
            f"matching name; add to config/set_group_overrides.json if a group exists:")
        for s in unmatched_sets:
            say(f"    {s['set_id']:<12} {s['name']!r}  released {s['release_date']}")
            near = [g for g in groups if norm_set(s["name"])[:7] in norm_set(g["name"])
                    or norm_set(g["name"])[:7] in norm_set(s["name"])]
            for g in near[:4]:
                say(f"        near: group_id={g['group_id']} {g['name']!r}")
    say()

    group_to_set = {v: k for k, v in set_to_group.items()}

    with open(os.path.join(PROC, "card_set_with_group.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["set_id", "name", "series", "release_date",
                    "printed_total", "total", "tcg_group_id"])
        for s in sets:
            w.writerow([s["set_id"], s["name"], s["series"], s["release_date"],
                        s["printed_total"], s["total"], set_to_group.get(s["set_id"], "")])

    # ---------------- 2. product  <->  card ----------------------------
    # index catalogue cards by (set_id, normalised number)
    cards_by_key = collections.defaultdict(list)
    for c in cards:
        cards_by_key[(c["set_id"], norm_number(c["number"]))].append(c)

    product_to_card = {}
    miss_no_group = miss_no_number = miss_no_card = miss_code_card = 0
    resolved_by_name = 0
    unresolved_examples, ambiguous_examples = [], []

    for p in products:
        gid = str(p["group_id"])
        sid = group_to_set.get(gid)
        if sid is None:
            miss_no_group += 1
            continue
        # "Code Card" products are online-redemption codes bundled with sealed
        # product, not collectible cards. They carry a price but no printed
        # number and no catalogue entry, so they are excluded by design.
        if (p.get("rarity") or "").strip().lower() == "code card":
            miss_code_card += 1
            continue
        key = (sid, norm_number(p["number"]))
        if not key[1]:
            miss_no_number += 1
            continue
        cand = cards_by_key.get(key, [])
        if len(cand) == 1:
            product_to_card[p["product_id"]] = cand[0]["card_id"]
        elif len(cand) > 1:
            # reprint sets reuse printed numbers -> fall back to the card name
            pn = norm_name(p["name"])
            exact = [c for c in cand if norm_name(c["name"]) == pn]
            if len(exact) == 1:
                product_to_card[p["product_id"]] = exact[0]["card_id"]
                resolved_by_name += 1
            else:
                miss_no_card += 1
                if len(ambiguous_examples) < 10:
                    ambiguous_examples.append(
                        (p["product_id"], p["name"], sid, key[1],
                         [c["card_id"] + "/" + c["name"] for c in cand]))
        else:
            miss_no_card += 1
            if len(unresolved_examples) < 15:
                unresolved_examples.append((p["product_id"], p["name"], sid, key[1]))

    in_scope_products = sum(1 for p in products if str(p["group_id"]) in group_to_set)
    say(f"[products] {in_scope_products:,} products sit in an in-scope set")
    say(f"[products] matched to a card: {len(product_to_card):,} "
        f"({100.0 * len(product_to_card) / max(in_scope_products, 1):.1f}% of in-scope)")
    say(f"[products]   of those, {resolved_by_name} needed the card NAME to "
        f"disambiguate a reused printed number")
    say(f"[products] excluded by design: {miss_code_card:,} Code Card products "
        f"(online redemption codes, not collectible cards)")
    say(f"[products] unmatched: {miss_no_card:,} in scope with no catalogue card, "
        f"{miss_no_number:,} with no usable printed number")
    covered = len(set(product_to_card.values()))
    say(f"[coverage] {covered:,} of {len(cards):,} catalogue cards "
        f"({100.0 * covered / max(len(cards), 1):.1f}%) have at least one "
        f"TCGplayer product and can therefore carry a price")
    say(f"[products] {miss_no_group:,} products ignored (group outside the project scope)")
    if unresolved_examples:
        say("[products] examples with no catalogue card (number normalised in brackets):")
        for pid, nm, sid, num in unresolved_examples:
            say(f"    product {pid:<8} {nm[:46]:<46} set={sid:<10} [{num}]")
    if ambiguous_examples:
        say("[products] examples still ambiguous after the name tie-break:")
        for pid, nm, sid, num, cs in ambiguous_examples:
            say(f"    product {pid:<8} {nm[:40]:<40} set={sid} [{num}] -> {cs}")
    say()

    # ---------------- 3. printings, discovered from the price feed -----
    # A printing exists because the price feed reports it: the products
    # endpoint does not enumerate Normal / Holofoil / Reverse Holofoil.
    price_files = sorted(glob.glob(os.path.join(RAW, "prices", "*.csv")))
    if not price_files:
        sys.exit("[error] no files in data/raw/prices/ - run 01_download_prices.py first")
    say(f"[prices] scanning {len(price_files)} daily files ...")

    in_scope_groups = set(group_to_set)
    seen = {}                                     # (product_id, sub_type) -> printing_id
    raw_rows = 0
    for fp in price_files:
        with open(fp, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                raw_rows += 1
                if r["group_id"] not in in_scope_groups:
                    continue
                k = (r["product_id"], r["sub_type_name"])
                if k not in seen:
                    seen[k] = len(seen) + 1
    say(f"[prices] {raw_rows:,} raw price rows across all Pokemon sets")
    say(f"[prices] {len(seen):,} distinct (product, printing) pairs inside the project scope")

    with_card = sum(1 for (pid, _st) in seen if pid in product_to_card)
    say(f"[printings] {with_card:,} resolve to a catalogue card "
        f"({100.0 * with_card / max(len(seen), 1):.1f}%); the rest are loaded with "
        f"card_id NULL so coverage stays measurable")

    with open(os.path.join(PROC, "printing.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["printing_id", "card_id", "product_id", "printing_name"])
        for (pid, st), prid in sorted(seen.items(), key=lambda kv: kv[1]):
            w.writerow([prid, product_to_card.get(pid, ""), pid, st])

    # ---------------- 4. the large fact table --------------------------
    out_fp = os.path.join(PROC, "price_history.csv")
    kept = dropped_dupe = 0
    date_seen = collections.Counter()
    emitted = set()
    with open(out_fp, "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["printing_id", "price_date", "low_price", "mid_price",
                    "high_price", "market_price", "direct_low_price"])
        for fp in price_files:
            with open(fp, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if r["group_id"] not in in_scope_groups:
                        continue
                    prid = seen.get((r["product_id"], r["sub_type_name"]))
                    if prid is None:
                        continue
                    key = (prid, r["price_date"])
                    if key in emitted:          # protects PRIMARY KEY (printing_id, price_date)
                        dropped_dupe += 1
                        continue
                    emitted.add(key)
                    w.writerow([prid, r["price_date"], r["low_price"], r["mid_price"],
                                r["high_price"], r["market_price"], r["direct_low_price"]])
                    kept += 1
                    date_seen[r["price_date"]] += 1

    say()
    say(f"[fact] price_history.csv: {kept:,} rows over {len(date_seen)} distinct dates")
    if date_seen:
        say(f"[fact] date range {min(date_seen)} .. {max(date_seen)}")
        say(f"[fact] rows/day: min {min(date_seen.values()):,} "
            f"max {max(date_seen.values()):,} avg {kept // len(date_seen):,}")
    if dropped_dupe:
        say(f"[fact] dropped {dropped_dupe:,} duplicate (printing, date) rows")
    say(f"[fact] file size {os.path.getsize(out_fp) / 1e6:.1f} MB")
    say()
    say("[next] python3 src/06_load_mysql.py")

    with open(os.path.join(RES, "05_match_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    print(f"\n[done] report saved to results/05_match_report.txt")


if __name__ == "__main__":
    main()
