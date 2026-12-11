#!/usr/bin/env bash
# Section A of the demo: the acquisition / transformation / loading pipeline.
# Press Enter to advance. Talk while each screen is up.
cd "$(dirname "$0")"

step () {            # step "<title>" "<command>"
  echo
  echo "════════════════════════════════════════════════════════"
  echo "  $1"
  echo "════════════════════════════════════════════════════════"
  echo "\$ $2"
  echo
  eval "$2"
  echo
  read -rp "── Enter to continue ──"
  clear
}

clear
step "1 / 4   THE PIPELINE" \
     "ls src/"

step "2 / 4   ACQUISITION  —  three public sources" \
     "python3 src/show_sources.py"

step "3 / 4   TRANSFORMATION  —  joining two sources with no shared key" \
     "less -R results/05_match_report.txt"

step "4 / 4   LOADING  —  what ended up in MySQL" \
     "mysql -u root -p pokemon_tcg -e \"SELECT table_name, table_rows, ROUND(data_length/1024/1024,1) AS data_mb, ROUND(index_length/1024/1024,1) AS index_mb FROM information_schema.tables WHERE table_schema='pokemon_tcg' ORDER BY data_length DESC\""

echo "Section A done."
echo
