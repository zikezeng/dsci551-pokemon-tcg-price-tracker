#!/usr/bin/env python3
"""
DSCI 551 Project - Step 03: Pokemon species data from PokeAPI.

Source : https://pokeapi.co/api/v2/pokemon-species?limit=2000   (dex number, name, generation)
         https://pokeapi.co/api/v2/pokemon/{id}                 (types)
Output : data/raw/pokemon.csv   dex_number, name, primary_type, secondary_type, generation

PokeAPI needs no key and sets no hard rate limit, but its fair-use policy asks
callers to cache locally -- so this script writes a cache and skips work on re-runs.
Species 1..1025 means ~1025 detail requests; at 0.2 s apart that is about 4 minutes.
"""
import csv, json, os, sys, time, urllib.request

ROOT  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW   = os.path.join(ROOT, "data", "raw")
CACHE = os.path.join(ROOT, "data", "raw", ".pokeapi_cache")
API   = "https://pokeapi.co/api/v2"


def get_json(url, cache_key=None, timeout=60):
    if cache_key:
        fp = os.path.join(CACHE, cache_key + ".json")
        if os.path.exists(fp):
            with open(fp, encoding="utf-8") as f:
                return json.load(f)
    req = urllib.request.Request(url, headers={"User-Agent": "DSCI551-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    if cache_key:
        os.makedirs(CACHE, exist_ok=True)
        with open(os.path.join(CACHE, cache_key + ".json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
    return data


def main():
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)

    print("[species] fetching species list ...")
    lst = get_json(f"{API}/pokemon-species?limit=2000", cache_key="species_list")
    entries = lst.get("results") or []
    print(f"[species] {len(entries)} species")

    rows = []
    for i, e in enumerate(entries, 1):
        slug = e["url"].rstrip("/").split("/")[-1]
        try:
            sp = get_json(f"{API}/pokemon-species/{slug}", cache_key=f"species_{slug}")
        except Exception as ex:
            print(f"  species {slug} failed: {ex}")
            continue
        dex = sp.get("id")
        gen = (sp.get("generation") or {}).get("name", "")        # "generation-iii"
        gen_num = {"i":1,"ii":2,"iii":3,"iv":4,"v":5,"vi":6,"vii":7,"viii":8,"ix":9,"x":10}\
                  .get(gen.split("-")[-1], None)
        name = sp.get("name", "")
        for n in sp.get("names") or []:
            if (n.get("language") or {}).get("name") == "en":
                name = n.get("name"); break

        primary = secondary = None
        try:
            pk = get_json(f"{API}/pokemon/{dex}", cache_key=f"pokemon_{dex}")
            types = sorted(pk.get("types") or [], key=lambda t: t.get("slot", 9))
            if len(types) > 0: primary   = (types[0].get("type") or {}).get("name")
            if len(types) > 1: secondary = (types[1].get("type") or {}).get("name")
        except Exception:
            pass

        rows.append([dex, name, primary, secondary, gen_num])
        if i % 100 == 0:
            print(f"  [{i}/{len(entries)}] ... {name}")
        time.sleep(0.2)

    rows.sort(key=lambda r: r[0])
    with open(os.path.join(RAW, "pokemon.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dex_number", "name", "primary_type", "secondary_type", "generation"])
        w.writerows(rows)
    print(f"\n[done] {len(rows):,} species written to data/raw/pokemon.csv")


if __name__ == "__main__":
    main()
