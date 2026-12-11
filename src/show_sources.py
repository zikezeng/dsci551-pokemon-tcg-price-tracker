#!/usr/bin/env python3
"""Print the three data sources and one sample price row (demo section A)."""
import csv, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

def rows(path):
    with open(path, encoding="utf-8") as f:
        return sum(1 for _ in csv.reader(f)) - 1

days = len(os.listdir("data/raw/prices"))
print(f"  TCGCSV daily price archives : {days} files")
print(f"  Pokemon TCG API catalogue   : {rows('data/processed/card_set.csv')} sets, "
      f"{rows('data/processed/card.csv'):,} cards")
print(f"  PokeAPI species             : {rows('data/raw/pokemon.csv'):,} species")
print()
print("  one row of the price feed:")
print()
latest = sorted(os.listdir("data/raw/prices"))[-1]
with open(os.path.join("data/raw/prices", latest), encoding="utf-8") as f:
    for i, line in enumerate(f):
        if i > 1:
            break
        print("    " + line.rstrip())
