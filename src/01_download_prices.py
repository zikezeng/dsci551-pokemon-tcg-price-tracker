#!/usr/bin/env python3
"""
DSCI 551 Project - Step 01: Download daily TCGplayer price archives from TCGCSV.

Source : https://tcgcsv.com/archive/tcgplayer/prices-YYYY-MM-DD.ppmd.7z
         (community nightly mirror of the TCGplayer pricing API; archives exist
          from 2024-02-08 onward, ~2-4 MB/day, PPMd-compressed, all categories)
Scope  : Pokemon only (TCGplayer categoryId = 3)
Layout inside each archive:  <YYYY-MM-DD>/<categoryId>/<groupId>/prices   (JSON)

Output : data/raw/prices/<YYYY-MM-DD>.csv
         price_date, group_id, product_id, sub_type_name,
         low_price, mid_price, high_price, market_price, direct_low_price

Archive etiquette (https://tcgcsv.com/docs): archives are immutable, so this
script skips any date already on disk, waits between requests, and aborts early
if extraction is failing rather than burning bandwidth on unusable downloads.

Usage:
    python3 src/01_download_prices.py --probe          # one day, verify it works
    python3 src/01_download_prices.py --days 180       # full run; safe to re-run
"""
import argparse, csv, datetime as dt, io, json, os, shutil, sys, tempfile, time
import urllib.error, urllib.request

CATEGORY_ID = "3"                    # Pokemon
ARCHIVE_URL = "https://tcgcsv.com/archive/tcgplayer/prices-{date}.ppmd.7z"
EARLIEST    = dt.date(2024, 2, 8)
ROOT        = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR     = os.path.join(ROOT, "data", "raw", "prices")
FIELDS      = ["price_date", "group_id", "product_id", "sub_type_name",
               "low_price", "mid_price", "high_price", "market_price", "direct_low_price"]

try:
    import py7zr
except ImportError:
    sys.exit("Missing dependency. Run:  python3 -m pip install py7zr")


def daterange(days, end):
    start = max(end - dt.timedelta(days=days - 1), EARLIEST)
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def fetch(url, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": "DSCI551-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def extract_pokemon_rows(blob, date_str):
    """Extract the archive to a temp dir and keep only category 3 (Pokemon) prices.

    Extracting to disk rather than reading members in memory keeps this working
    across py7zr versions (1.x has no SevenZipFile.read/readall).
    """
    rows = []
    tmp = tempfile.mkdtemp(prefix="tcgcsv_")
    try:
        with py7zr.SevenZipFile(io.BytesIO(blob), mode="r") as z:
            z.extractall(path=tmp)
        for dirpath, _dirs, files in os.walk(tmp):
            for fn in files:
                if fn != "prices":
                    continue
                full = os.path.join(dirpath, fn)
                parts = os.path.normpath(full).split(os.sep)
                # .../<date>/<categoryId>/<groupId>/prices
                if len(parts) < 3 or parts[-3] != CATEGORY_ID:
                    continue
                group_id = parts[-2]
                try:
                    with open(full, encoding="utf-8") as f:
                        payload = json.load(f)
                except Exception:
                    continue
                for r in payload.get("results") or []:
                    rows.append({
                        "price_date":       date_str,
                        "group_id":         group_id,
                        "product_id":       r.get("productId"),
                        "sub_type_name":    r.get("subTypeName"),
                        "low_price":        r.get("lowPrice"),
                        "mid_price":        r.get("midPrice"),
                        "high_price":       r.get("highPrice"),
                        "market_price":     r.get("marketPrice"),
                        "direct_low_price": r.get("directLowPrice"),
                    })
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return rows


def write_day(date_str, rows):
    tmp = os.path.join(OUT_DIR, f".{date_str}.csv.part")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, os.path.join(OUT_DIR, f"{date_str}.csv"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--end", default=None, help="last date YYYY-MM-DD (default: yesterday UTC)")
    ap.add_argument("--sleep", type=float, default=1.5)
    ap.add_argument("--probe", action="store_true",
                    help="download and parse a single day, then stop (use this first)")
    args = ap.parse_args()

    end = (dt.datetime.strptime(args.end, "%Y-%m-%d").date() if args.end
           else dt.datetime.utcnow().date() - dt.timedelta(days=1))
    os.makedirs(OUT_DIR, exist_ok=True)

    if args.probe:
        ds = end.isoformat()
        print(f"[probe] {ARCHIVE_URL.format(date=ds)}")
        blob = fetch(ARCHIVE_URL.format(date=ds))
        print(f"[probe] downloaded {len(blob)/1e6:.2f} MB")
        rows = extract_pokemon_rows(blob, ds)
        if not rows:
            sys.exit("[probe] FAILED: no Pokemon rows extracted")
        write_day(ds, rows)
        groups = {r["group_id"] for r in rows}
        print(f"[probe] OK: {len(rows):,} Pokemon price rows across {len(groups)} groups")
        print(f"[probe] sample: {rows[0]}")
        print(f"[probe] wrote {OUT_DIR}/{ds}.csv")
        print("[probe] looks good -> now run:  python3 src/01_download_prices.py --days 180")
        return

    dates = list(daterange(args.days, end))
    todo  = [d for d in dates if not os.path.exists(os.path.join(OUT_DIR, f"{d}.csv"))]
    print(f"[plan] {len(dates)} dates ({dates[0]} .. {dates[-1]}), "
          f"{len(dates) - len(todo)} on disk, {len(todo)} to download")

    ok = skipped = failed = 0
    total_rows = 0
    consecutive_fail = 0
    for i, d in enumerate(todo, 1):
        ds = d.isoformat()
        try:
            blob = fetch(ARCHIVE_URL.format(date=ds))
        except urllib.error.HTTPError as e:
            print(f"[{i}/{len(todo)}] {ds}  HTTP {e.code} - no archive, skipping")
            skipped += 1
            time.sleep(args.sleep)
            continue
        except Exception as e:
            print(f"[{i}/{len(todo)}] {ds}  download failed: {e}")
            failed += 1
            consecutive_fail += 1
        else:
            try:
                rows = extract_pokemon_rows(blob, ds)
            except Exception as e:
                print(f"[{i}/{len(todo)}] {ds}  extract failed: {e}")
                failed += 1
                consecutive_fail += 1
            else:
                if rows:
                    write_day(ds, rows)
                    ok += 1
                    total_rows += len(rows)
                    consecutive_fail = 0
                    print(f"[{i}/{len(todo)}] {ds}  {len(rows):>7,} rows  "
                          f"({len(blob)/1e6:.1f} MB)")
                else:
                    print(f"[{i}/{len(todo)}] {ds}  no Pokemon rows, skipping")
                    skipped += 1
                    consecutive_fail = 0

        # Guard: never keep downloading if nothing is being saved.
        if ok == 0 and consecutive_fail >= 1:
            sys.exit(f"\n[abort] the first date failed, so nothing is being saved. "
                     f"Fix the error above before re-running "
                     f"(no point downloading {len(todo)} archives that cannot be used).")
        if consecutive_fail >= 3:
            sys.exit(f"\n[abort] 3 consecutive failures - stopping to avoid wasting "
                     f"bandwidth. {ok} days already saved; re-run to resume.")

        time.sleep(args.sleep)

    print(f"\n[done] {ok} days saved ({total_rows:,} price rows), "
          f"skipped {skipped}, failed {failed}")
    print(f"[done] files in {OUT_DIR}")
    if failed:
        print("[hint] re-run the same command to retry failures (saved days are skipped)")


if __name__ == "__main__":
    main()
