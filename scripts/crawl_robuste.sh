#!/bin/bash
# Retry loop around `land crawl`, in rounds of --limit=100 pages.
#
# Usage: bash scripts/crawl_robuste.sh LAND_NAME [ROUNDS]
#   LAND_NAME  the land to crawl (required)
#   ROUNDS     number of rounds (default: 230)
#
# A round is retried when `land crawl` exits non-zero, which it does when
# the land is unknown, when every page it attempted failed, or when a write
# was lost to a lock held by another writer. A round where some pages failed
# exits 0, with its count, and is not retried.

if [ -z "${1:-}" ] || ! [[ "${2:-230}" =~ ^[0-9]+$ ]]; then
    echo "Usage: bash scripts/crawl_robuste.sh LAND_NAME [ROUNDS]" >&2
    exit 2
fi
LAND_NAME="$1"
ROUNDS="${2:-230}"

MAX_RETRIES=3
LOG_FILE="crawl_errors.log"

success_count=0
fail_count=0

try_block() {
    echo "Début du tour $1 - Tentative $2"
    python mywi.py land crawl --name="$LAND_NAME" --depth=0 --limit=100 2>&1
    return $?
}

catch_block() {
    echo "[ERREUR] Tour $1 échoué, nouvelle tentative dans $2 secondes..."
    sleep $2
}

for ((i=1; i<=ROUNDS; i++)); do
    attempt=1
    success=0
    
    while [ $attempt -le $MAX_RETRIES ]; do
        if try_block $i $attempt; then
            success=1
            break
        else
            catch_block $i $((attempt * 2))
            ((attempt++))
        fi
    done

    if [ $success -eq 1 ]; then
        ((success_count++))
        echo "Tour $i réussi après $((attempt)) tentatives" >> "$LOG_FILE"
    else
        ((fail_count++))
        echo "ECHEC CRITIQUE: Tour $i après $MAX_RETRIES tentatives" >> "$LOG_FILE"
    fi

    sleep 1  # Pause de 1 seconde entre les tours
    echo "Fin du tour $i"
    echo "-----------------------------------"
    echo ""  # Ligne vide pour la lisibilité
    echo "Logs du tour $i enregistrés dans $LOG_FILE"
 
done

echo "Rapport final:"
echo "Tours réussis: $success_count"
echo "Tours échoués: $fail_count"
echo "Logs détaillés disponibles dans: $LOG_FILE"
