#!/usr/bin/env python3
"""
DSCI 551 Project - Step 04: Card catalogue from the Pokemon TCG API data set.

Source : https://github.com/PokemonTCG/pokemon-tcg-data  (MIT licensed; this is
         the official data repository behind the pokemontcg.io REST API, so it
         carries identical fields while costing one request instead of ~180
         paginated API calls and needing no API key)
Scope  : English sets with releaseDate >= 2021-10-01  -> 42 sets, 6,527 cards
Output : data/processed/card_set.csv
         data/processed/card.csv
         data/processed/card_pokemon.csv

Measured data-quality facts this step reports (they drive the report's
cleaning section and the LEFT vs INNER JOIN decisions in the query workload):
  - 1,437 cards have no artist
  - 1,055 cards have no national Pokedex number (Trainer / Energy cards)
  -    15 cards have no rarity
  - (set_id, number) is NOT unique: 4 reprint sets reuse printed numbers
"""
import collections, csv, datetime as dt, json, os, subprocess, sys

ROOT   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW    = os.path.join(ROOT, "data", "raw")
PROC   = os.path.join(ROOT, "data", "processed")
REPO   = os.path.join(RAW, "pokemon-tcg-data")
REPO_URL = "https://github.com/PokemonTCG/pokemon-tcg-data.git"
CUTOFF = "2021/10/01"          # the source stores dates as YYYY/MM/DD


def ensure_repo():
    if os.path.isdir(os.path.join(REPO, ".git")):
        print("[repo] already cloned, pulling latest ...")
        subprocess.run(["git", "-C", REPO, "pull", "--quiet"], check=False)
    else:
        print(f"[repo] cloning {REPO_URL} (~30 MB) ...")
        os.makedirs(RAW, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "1", "--quiet", REPO_URL, REPO], check=True)
    if not os.path.exists(os.path.join(REPO, "sets", "en.json")):
        sys.exit("[repo] clone looks wrong: sets/en.json missing")


def main():
    ensure_repo()
    os.makedirs(PROC, exist_ok=True)

    sets = [s for s in json.load(open(os.path.join(REPO, "sets", "en.json"), encoding="utf-8"))
            if s.get("releaseDate", "") >= CUTOFF]
    sets.sort(key=lambda s: s["releaseDate"])
    print(f"[sets] {len(sets)} English sets released on/after {CUTOFF}")

    with open(os.path.join(PROC, "card_set.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["set_id", "name", "series", "release_date", "printed_total", "total"])
        for s in sets:
            w.writerow([s["id"], s["name"], s.get("series") or "",
                        s["releaseDate"].replace("/", "-"),
                        s.get("printedTotal") or "", s.get("total") or ""])

    cards, cp = [], []
    no_artist = no_rarity = no_dex = 0
    for s in sets:
        p = os.path.join(REPO, "cards", "en", f"{s['id']}.json")
        if not os.path.exists(p):
            print(f"[warn] no card file for set {s['id']}")
            continue
        for c in json.load(open(p, encoding="utf-8")):
            hp = c.get("hp")
            hp = hp if (hp or "").isdigit() else ""        # a few cards print 'None'
            cards.append([c["id"], s["id"], c["name"], c.get("number") or "",
                          c.get("rarity") or "", c.get("supertype") or "",
                          ";".join(c.get("subtypes") or []),
                          ";".join(c.get("types") or []),
                          c.get("artist") or "", hp, c.get("regulationMark") or ""])
            if not c.get("artist"): no_artist += 1
            if not c.get("rarity"): no_rarity += 1
            dexes = c.get("nationalPokedexNumbers") or []
            if not dexes: no_dex += 1
            for d in dexes:
                cp.append([c["id"], d])

    with open(os.path.join(PROC, "card.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["card_id", "set_id", "name", "number", "rarity", "supertype",
                    "subtypes", "types", "artist", "hp", "regulation_mark"])
        w.writerows(cards)
    with open(os.path.join(PROC, "card_pokemon.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["card_id", "dex_number"])
        w.writerows(cp)

    dup = [k for k, v in collections.Counter((c[1], c[3]) for c in cards).items() if v > 1]
    multi = sum(1 for _, v in collections.Counter(x[0] for x in cp).items() if v > 1)

    print(f"[cards] {len(cards):,} cards, {len(cp):,} card-species links")
    print(f"[quality] no artist: {no_artist:,} | no rarity: {no_rarity} | no Pokedex #: {no_dex:,}")
    print(f"[quality] duplicate (set_id, number) keys: {len(dup)}  -> card_id must stay the PK")
    print(f"[quality] cards depicting >1 species: {multi}  -> card:pokemon is 1:0..1 in this scope")
    print(f"[done] wrote card_set.csv, card.csv, card_pokemon.csv to data/processed/")


if __name__ == "__main__":
    main()
