#!/usr/bin/env python3
"""
DSCI 551 Project - Step 02: TCGCSV product catalogue (the price-side identity).

Why this step exists: the daily price archive identifies rows only by
`productId` + `subTypeName`. To attach a price to a card we need TCGplayer's
product list, which carries the card's name, number and rarity.

Source : https://tcgcsv.com/tcgplayer/3/groups          (Pokemon groups == sets)
         https://tcgcsv.com/tcgplayer/3/{groupId}/products
Output : data/raw/tcg_groups.csv      group_id, name, abbreviation, published_on
         data/raw/tcg_products.csv    product_id, group_id, name, clean_name,
                                      number, rarity, card_type, url
Volume : ~42 groups in scope -> ~1 request each, 1 s apart.
"""
import csv, datetime as dt, json, os, sys, time, urllib.request

CATEGORY_ID = 3
BASE  = "https://tcgcsv.com/tcgplayer"
ROOT  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW   = os.path.join(ROOT, "data", "raw")
# Scope of the project: English sets released from October 2021 onward.
CUTOFF = dt.date(2021, 10, 1)


def get_json(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "DSCI551-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ext(product, key):
    """Read one extendedData entry (Number, Rarity, Card Type, ...)."""
    for e in product.get("extendedData") or []:
        if e.get("name") == key:
            return e.get("value")
    return None


def main():
    os.makedirs(RAW, exist_ok=True)

    print("[groups] fetching Pokemon groups ...")
    groups = get_json(f"{BASE}/{CATEGORY_ID}/groups").get("results") or []
    print(f"[groups] {len(groups)} total Pokemon groups on TCGCSV")

    in_scope = []
    for g in groups:
        pub = (g.get("publishedOn") or "")[:10]
        try:
            d = dt.date.fromisoformat(pub)
        except ValueError:
            continue
        if d >= CUTOFF:
            in_scope.append(g)
    in_scope.sort(key=lambda g: g.get("publishedOn") or "")
    print(f"[groups] {len(in_scope)} groups published on/after {CUTOFF}")

    with open(os.path.join(RAW, "tcg_groups.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group_id", "name", "abbreviation", "published_on"])
        for g in in_scope:
            w.writerow([g.get("groupId"), g.get("name"), g.get("abbreviation"),
                        (g.get("publishedOn") or "")[:10]])

    out = open(os.path.join(RAW, "tcg_products.csv"), "w", newline="", encoding="utf-8")
    w = csv.writer(out)
    w.writerow(["product_id", "group_id", "name", "clean_name",
                "number", "rarity", "card_type", "url"])
    kept = 0
    for i, g in enumerate(in_scope, 1):
        gid = g.get("groupId")
        try:
            prods = get_json(f"{BASE}/{CATEGORY_ID}/{gid}/products").get("results") or []
        except Exception as e:
            print(f"[{i}/{len(in_scope)}] group {gid} {g.get('name')!r} FAILED: {e}")
            time.sleep(1.0)
            continue
        n = 0
        for p in prods:
            number = ext(p, "Number")
            rarity = ext(p, "Rarity")
            # A product with a Number or Rarity is a single card; everything else
            # (booster boxes, sleeves, tins) is sealed product and out of scope.
            if not number and not rarity:
                continue
            w.writerow([p.get("productId"), gid, p.get("name"), p.get("cleanName"),
                        number, rarity, ext(p, "Card Type"), p.get("url")])
            n += 1
        kept += n
        print(f"[{i}/{len(in_scope)}] group {gid:>6} {g.get('name')[:38]:<38} "
              f"{len(prods):>5} products -> {n:>5} cards")
        time.sleep(1.0)
    out.close()
    print(f"\n[done] {kept:,} card products written to data/raw/tcg_products.csv")


if __name__ == "__main__":
    main()
