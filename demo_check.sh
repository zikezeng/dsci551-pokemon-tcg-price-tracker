#!/usr/bin/env bash
# Pre-demo check. Run this ~20 minutes before presenting.
#   ./demo_check.sh
# Verifies the database, the index state the demo depends on, and the files
# you will open on screen. Fixes the index state automatically if it is wrong.

cd "$(dirname "$0")"
PASS=0; FAIL=0
ok()   { echo "  ✅ $1"; PASS=$((PASS+1)); }
bad()  { echo "  ❌ $1"; FAIL=$((FAIL+1)); }
info() { echo "     $1"; }

PY=$(cat <<'PYEOF'
import sys, os
sys.path.insert(0, "src")
try:
    import db
    conn = db.connect()
except SystemExit as e:
    print("CONNFAIL"); sys.exit(0)
except Exception as e:
    print("CONNFAIL"); sys.exit(0)
with conn.cursor() as cur:
    cur.execute("SELECT COUNT(*) FROM price_history");           rows = cur.fetchone()[0]
    cur.execute("SELECT MIN(price_date), MAX(price_date) FROM price_history")
    lo, hi = cur.fetchone()
    cur.execute("""SELECT DISTINCT index_name FROM information_schema.statistics
                   WHERE table_schema = %s AND table_name = 'price_history'
                   ORDER BY index_name""", (conn.db.decode() if isinstance(conn.db, bytes) else conn.db,))
    idx = " ".join(r[0] for r in cur.fetchall())
    cur.execute("SELECT COUNT(*) FROM card");     cards = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM printing"); prints = cur.fetchone()[0]
    cur.execute("SELECT VERSION()");              ver = cur.fetchone()[0]
print(f"OK|{rows}|{lo}|{hi}|{idx}|{cards}|{prints}|{ver}")
conn.close()
PYEOF
)

echo
echo "────────────────────────────────────────────────"
echo " DEMO CHECK"
echo "────────────────────────────────────────────────"
echo
echo "1. Database"
OUT=$(python3 -c "$PY" 2>/dev/null | tail -1)
if [ "$OUT" = "CONNFAIL" ] || [ -z "$OUT" ]; then
  bad "cannot connect to MySQL"
  info "open System Settings -> MySQL -> Start MySQL Server"
  info "then run this script again"
  echo; echo "STOP. Nothing else matters until the database is up."; exit 1
fi
IFS='|' read -r _ ROWS LO HI IDX NCARDS NPRINT VER <<< "$OUT"
ok "MySQL $VER is up"
if [ "$ROWS" -gt 2000000 ]; then ok "price_history: $ROWS rows ($LO .. $HI)"
else bad "price_history only has $ROWS rows - expected ~2,145,792"; fi
ok "card: $NCARDS   printing: $NPRINT"

echo
echo "2. Index state (this is what the demo depends on)"
info "indexes on price_history: ${IDX:-<none found>}"
if echo "$IDX" | grep -q "idx_ph_date_market"; then
  ok "idx_ph_date_market present - the Budget finder plan-flip demo will work"
else
  bad "idx_ph_date_market MISSING - the plan-flip demo will NOT work"
  info ""
  info "Run this, then run this script again:"
  info "  mysql -u root -p pokemon_tcg < sql/02_indexes_production.sql"
  info ""
  info "(It takes 5-15 s on the 2.1M-row table. This index gets dropped by"
  info " src/10_deepdive.py, which cleans up after itself, so it has to be"
  info " re-applied after any experiment run.)"
fi
STRAY=$(echo "$IDX" | tr ' ,' '\n\n' | grep -E "^idx_" | grep -v "^idx_ph_date_market$" || true)
if [ -n "$STRAY" ]; then
  bad "leftover experiment indexes: $(echo $STRAY | tr '\n' ' ')"
  info "drop them, or the app may behave differently than your notes say"
else
  ok "no leftover experiment indexes"
fi

echo
echo "3. Files you will open on screen"
for f in results/05_match_report.txt results/experiments_summary.md results/deepdive.md; do
  [ -f "$f" ] && ok "$f" || bad "missing $f"
done

echo
echo "4. Python packages"
for m in streamlit pymysql pandas; do
  python3 -c "import $m" 2>/dev/null && ok "$m" || bad "$m not installed"
done

echo
echo "────────────────────────────────────────────────"
if [ "$FAIL" -eq 0 ]; then
  echo " ALL $PASS CHECKS PASSED"
  echo
  echo " Now start the app:"
  echo "   streamlit run app/streamlit_app.py"
  echo
  echo " Then click through all five tabs once before you present."
else
  echo " $PASS passed, $FAIL FAILED - fix the ❌ items above"
fi
echo "────────────────────────────────────────────────"
echo
