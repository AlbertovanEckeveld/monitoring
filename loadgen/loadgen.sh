#!/usr/bin/env bash
# Load generator: ~15 minuten afwisselende S3-belasting op één opslagsysteem, met warp.
# Bedoeld om de dashboards en checks te vullen, niet als officiële benchmark (daarvoor de testmatrix).
#
#   ./loadgen/loadgen.sh <ceph|seaweedfs|rustfs> [opties]
#   ./loadgen/ceph.sh | seaweedfs.sh | rustfs.sh [opties]      # zelfde, met het systeem al ingevuld
#
# Fasen (verdeeld over --duur, standaard 15m):
#   1. put    64KiB        20%   schrijven
#   2. get    64KiB        25%   lezen (dataset wordt eerst gevuld)
#   3. mixed  1MiB         35%   casusmix GET 70 / HEAD 25 / PUT 4 / DELETE 1 tot verzadiging
#   4. mixed  4KiB  tempo  20%   casusmix op --rps (standaard 1365 req/s, TC6-tempo)
# Het vullen van de dataset vóór get/mixed komt bovenop de faseduur.
#
# Opties:
#   --env BESTAND     S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY (standaard: <systeem>-s3.env in de repo-root).
#                     Zonder S3_ENDPOINT: alle nodes van het systeem uit hosts.md op de standaardpoort
#                     (ceph 8080, seaweedfs 8333, rustfs 9000).
#   --duur DUUR       totale belastingsduur: 15m, 900s, 1h (standaard 15m)
#   --concurrent N    gelijktijdige requests (standaard 32)
#   --rps N           tempo van fase 4 (standaard 1365)
#   --fasen LIJST     subset, bv. put,mixed (standaard put,get,mixed,tempo)
#   --dry-run         alleen tonen wat er draait
#
# Met bench.env (GRAFANA_URL + GRAFANA_TOKEN) krijgt elke fase een annotatie-regio in Grafana.
# Draai op de monitoring-VM (in de VPC). Op de achtergrond: nohup ./loadgen/ceph.sh > /dev/null 2>&1 &
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"

die()  { echo "$*" >&2; exit 1; }
warn() { printf '\033[33mWAARSCHUWING: %s\033[0m\n' "$*" >&2; }

SYSTEM="${1:-}"; [[ $# -gt 0 ]] && shift
[[ "$SYSTEM" =~ ^(ceph|seaweedfs|rustfs)$ ]] || die "Gebruik: $0 <ceph|seaweedfs|rustfs> [opties]  (--help)"

ENV_FILE="" DUUR=15m CONC=32 RPS=1365 FASEN="put,get,mixed,tempo" DRY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)        ENV_FILE="$2"; shift 2 ;;
    --duur)       DUUR="$2"; shift 2 ;;
    --concurrent) CONC="$2"; shift 2 ;;
    --rps)        RPS="$2"; shift 2 ;;
    --fasen)      FASEN="$2"; shift 2 ;;
    --dry-run)    DRY=1; shift ;;
    -h|--help)    sed -n '2,25p' "$0"; exit 0 ;;
    *) die "Onbekende optie: $1" ;;
  esac
done

# Duur naar seconden
case "$DUUR" in
  *h) TOTAL=$(( ${DUUR%h} * 3600 )) ;;
  *m) TOTAL=$(( ${DUUR%m} * 60 )) ;;
  *s) TOTAL=${DUUR%s} ;;
  *[!0-9]*|"") die "--duur: gebruik bv. 15m, 900s of 1h" ;;
  *)  TOTAL=$DUUR ;;
esac
(( TOTAL >= 120 )) || die "--duur moet minstens 2m zijn"

# ------------------------------------------------------------------ S3-gegevens
ENV_FILE="${ENV_FILE:-$ROOT/$SYSTEM-s3.env}"
[[ -f "$ENV_FILE" ]] || die "Niet gevonden: $ENV_FILE (S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY)"
set -a; . "$ENV_FILE"; set +a
: "${S3_ACCESS_KEY:?ontbreekt in $ENV_FILE}" "${S3_SECRET_KEY:?ontbreekt in $ENV_FILE}"

if [[ -z "${S3_ENDPOINT:-}" ]]; then
  declare -A PORT=([ceph]=8080 [seaweedfs]=8333 [rustfs]=9000)
  S3_ENDPOINT="$(awk -v s="$SYSTEM" -v p="${PORT[$SYSTEM]}" \
    '$1 ~ /:$/ && $3 == s && $2 != "?" { printf "%s%s:%s", (n++ ? "," : ""), $2, p }' "$ROOT/hosts.md")"
  [[ -n "$S3_ENDPOINT" ]] || die "Geen S3_ENDPOINT in $ENV_FILE en geen $SYSTEM-nodes in hosts.md"
fi

command -v warp >/dev/null || { (( DRY )) && warn "warp niet gevonden" || die "warp niet gevonden (~/.local/bin/warp)"; }

GRAFANA_ON=0
if [[ -f "$ROOT/bench.env" ]]; then set -a; . "$ROOT/bench.env"; set +a; fi
[[ -n "${GRAFANA_URL:-}" && -n "${GRAFANA_TOKEN:-}" ]] && command -v jq >/dev/null && GRAFANA_ON=1

COMMON=(--host="$S3_ENDPOINT" --access-key="$S3_ACCESS_KEY" --secret-key="$S3_SECRET_KEY"
        --lookup=path --concurrent="$CONC" --bucket="loadgen-$SYSTEM")
[[ "${S3_TLS:-0}" == 1 ]] && COMMON+=(--tls)
MIX=(--get-distrib="${MIX_GET:-70}" --stat-distrib="${MIX_HEAD:-25}" --put-distrib="${MIX_PUT:-4}" --delete-distrib="${MIX_DELETE:-1}")

mkdir -p "$ROOT/results"
STAMP="$(date +%Y%m%dT%H%M%S)"
LOG="$ROOT/results/${STAMP}_${SYSTEM}_loadgen.log"

annotate() {  # annotate <fase> <start_ms> <eind_ms>
  (( GRAFANA_ON )) || return 0
  jq -n --argjson t "$2" --argjson e "$3" --arg s "$SYSTEM" --arg f "$1" \
    '{time:$t, timeEnd:$e, tags:["loadgen",$s,$f], text:("<b>\($s): loadgen \($f)</b>")}' \
  | curl -fsS -o /dev/null -H "Authorization: Bearer $GRAFANA_TOKEN" -H "Content-Type: application/json" \
      -X POST "$GRAFANA_URL/api/annotations" --data-binary @- || warn "Grafana-annotatie mislukt"
}

fase() {  # fase <naam> <aandeel%> <warp-args...>
  local name="$1" pct="$2"; shift 2
  local secs=$(( TOTAL * pct / 100 ))
  local cmd=(warp "$@" --duration="${secs}s" "${COMMON[@]}"
             --benchdata="$ROOT/results/${STAMP}_${SYSTEM}_loadgen-$name")
  local shown; shown="$(printf '%q ' "${cmd[@]}" | sed -E 's/(--(access|secret)-key=)[^ ]+/\1***/g')"
  echo; echo ">>> [$SYSTEM] fase $name: ${secs}s  ($(date +%H:%M:%S))"; echo "    $shown"
  (( DRY )) && return 0
  local t0; t0="$(date +%s%3N)"
  { echo "# fase=$name start=$(date -Is)"; echo "# $shown"; } >> "$LOG"
  "${cmd[@]}" 2>&1 | tee -a "$LOG" || warn "fase $name: warp gaf een fout (zie $LOG)"
  annotate "$name" "$t0" "$(date +%s%3N)"
}

echo "Systeem: $SYSTEM   endpoint(s): $S3_ENDPOINT   duur: ${TOTAL}s   concurrency: $CONC   fasen: $FASEN"
(( DRY )) || echo "Log: $LOG"
START=$(date +%s)

IFS=, read -ra F <<<"$FASEN"
for f in "${F[@]}"; do
  case "$f" in
    put)   fase put   20 put   --obj.size=64KiB ;;
    get)   fase get   25 get   --obj.size=64KiB --objects=5000 ;;
    mixed) fase mixed 35 mixed --obj.size=1MiB  --objects=1000 "${MIX[@]}" ;;
    tempo) fase tempo 20 mixed --obj.size=4KiB  --objects=5000 --rps-limit="$RPS" "${MIX[@]}" ;;
    *) die "Onbekende fase: $f (put, get, mixed, tempo)" ;;
  esac
done

(( DRY )) && exit 0
END=$(date +%s)
echo
echo "Klaar in $(( (END - START) / 60 ))m$(( (END - START) % 60 ))s. Log: $LOG"
echo "Controleren: ./checks/${SYSTEM}_check.py --van $(date -d @"$START" +%H:%M) --tot $(date -d @"$END" +%H:%M)"
