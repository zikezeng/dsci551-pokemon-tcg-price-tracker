#!/usr/bin/env bash
# Section B of the demo: the implemented schema, representative data,
# the relationships, and the size. Press Enter to advance.
cd "$(dirname "$0")"

step () {
  echo
  echo "════════════════════════════════════════════════════════"
  echo "  $1"
  echo "════════════════════════════════════════════════════════"
  echo
  eval "$2"
  echo
  read -rp "── Enter to continue ──"
  clear
}

read -rsp "MySQL password: " PW; echo
M="mysql -u root -p$PW pokemon_tcg"

clear
step "1 / 3   THE IMPLEMENTED SCHEMA" \
     "$M -e 'SHOW TABLES'; echo; echo '  price_history, the one that matters:'; echo; \
      $M -e 'SHOW CREATE TABLE price_history\\G' | sed 's/^/  /'"

step "2 / 3   REPRESENTATIVE DATA  —  one card through every relationship" \
     "$M -t < sql/demo_b_representative.sql"

step "3 / 3   DATABASE SIZE" \
     "$M -e \"SELECT table_name, table_rows, ROUND(data_length/1024/1024,1) AS data_mb, ROUND(index_length/1024/1024,1) AS index_mb FROM information_schema.tables WHERE table_schema='pokemon_tcg' ORDER BY data_length DESC\""

echo "Section B done."
echo
