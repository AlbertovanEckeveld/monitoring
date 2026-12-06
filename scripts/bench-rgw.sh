#!/usr/bin/env bash
# S3-benchmarks (T1, TC6) met warp tegen de S3-gateway: Ceph RGW, SeaweedFS s3 of RustFS.
# Zelfde testnamen voor beide systemen, zodat het vergelijkingsdashboard ze naast elkaar zet.
# Draai op de loadgenerator (in dezelfde VPC als het cluster), niet op een laptop: zie README.
#
#   ./scripts/bench-rgw.sh <ceph|seaweedfs|rustfs> [opties]
#
# Opties:
#   --env BESTAND       S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY (standaard: <system>-s3.env;
#                       gemaakt door setup-ceph.sh / setup-rustfs.sh). Meerdere endpoints: komma-gescheiden,
#                       warp verdeelt de requests zelf (geen load balancer, §7.5).
#   --tests LIJST       put,get,mixed,tc6 (standaard: put,get,mixed)
#                         put   = alleen schrijven        get = alleen lezen (dataset eerst gevuld)
#                         mixed = casusmix tot verzadiging tc6 = casusmix op vast tempo (--rps)
#   --sizes LIJST       K1,K2,K3,K4 = 4KiB, 64KiB, 1MiB, 16MiB (standaard: alle, §7.6)
#   --reps N            herhalingen per test (standaard 5, §7.8)
#   --duration DUUR     per run, inclusief 1 min opwarmen (standaard 6m)
#   --concurrent N      gelijktijdige requests (standaard 32)
#   --rps N             doeltempo voor tc6 (standaard 1365 = SE3)
#   --tc6-duration DUUR duur van tc6 (standaard 30m; "[duur vaststellen]" in TC6)
#   --dry-run           alleen de commando's tonen
#   --install-warp      warp bouwen en installeren in ~/.local/bin (via docker of go)
#
# Casusmix (AP-aanname, vastleggen in tabel P.2): 95% lezen, 5% schrijven, standaard verdeeld als
#   GET 70 / HEAD 25 / PUT 4 / DELETE 1. Aanpassen met MIX_GET, MIX_HEAD, MIX_PUT, MIX_DELETE (som = 100).
#
# Met bench.env (Grafana-token) loopt elke run via run-bench.sh: annotatie, serversamenvatting
# en Pushgateway. Zonder bench.env draait warp kaal en staat alleen de warp-uitvoer in results/.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WARP_VERSION="${WARP_VERSION:-v1.8.2}"

SYSTEM="${1:-}"; [[ $# -gt 0 ]] && shift
ENV_FILE="" TESTS="put,get,mixed" SIZES="K1,K2,K3,K4" REPS=5 DURATION=6m CONC=32 RPS=1365 TC6_DURATION=30m
DRY=0 INSTALL=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)          ENV_FILE="$2"; shift 2 ;;
    --tests)        TESTS="$2"; shift 2 ;;
    --sizes)        SIZES="$2"; shift 2 ;;
    --reps)         REPS="$2"; shift 2 ;;
    --duration)     DURATION="$2"; shift 2 ;;
    --concurrent)   CONC="$2"; shift 2 ;;
    --rps)          RPS="$2"; shift 2 ;;
    --tc6-duration) TC6_DURATION="$2"; shift 2 ;;
    --dry-run)      DRY=1; shift ;;
    --install-warp) INSTALL=1; shift ;;
    -h|--help)      sed -n '2,30p' "$0"; exit 0 ;;
    *) echo "Onbekende optie: $1" >&2; exit 1 ;;
  esac
done

warn() { printf '\033[33mWAARSCHUWING: %s\033[0m\n' "$*" >&2; }
die()  { echo "$*" >&2; exit 1; }

# ------------------------------------------------------------------ warp
install_warp() {
  mkdir -p "$HOME/.local/bin"
  # MinIO publiceert sinds v1.3.1 geen gewone binaries meer; daarom zelf bouwen (vastgezette versie).
  if command -v go >/dev/null; then
    GOBIN="$HOME/.local/bin" go install "github.com/minio/warp@$WARP_VERSION"
  elif command -v docker >/dev/null; then
    local d=docker; docker info >/dev/null 2>&1 || d="sudo docker"
    $d run --rm -v "$HOME/.local/bin:/out" -e GOBIN=/out -e GOFLAGS=-buildvcs=false golang:1.26 \
      sh -c "go install github.com/minio/warp@$WARP_VERSION && chown $(id -u):$(id -g) /out/warp"
  else
    die "Geen go of docker gevonden om warp te bouwen."
  fi
  echo "warp geïnstalleerd: $HOME/.local/bin/warp ($WARP_VERSION)"
}
(( INSTALL )) && install_warp
[[ -z "$SYSTEM" && $INSTALL -eq 1 ]] && exit 0
[[ "$SYSTEM" =~ ^(ceph|seaweedfs|rustfs)$ ]] || die "Gebruik: $0 <ceph|seaweedfs|rustfs> [opties]  (--help)"

export PATH="$HOME/.local/bin:$PATH"
if ! command -v warp >/dev/null; then
  (( DRY )) && warn "warp niet gevonden (installeer met --install-warp)" || die "warp niet gevonden. Installeer met: $0 --install-warp"
fi

# ------------------------------------------------------------------ S3-gegevens
ENV_FILE="${ENV_FILE:-$ROOT/$SYSTEM-s3.env}"
[[ -f "$ENV_FILE" ]] || die "Niet gevonden: $ENV_FILE (S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY)"
set -a; . "$ENV_FILE"; set +a
: "${S3_ENDPOINT:?ontbreekt in $ENV_FILE}" "${S3_ACCESS_KEY:?}" "${S3_SECRET_KEY:?}"

MIX_GET="${MIX_GET:-70}" MIX_HEAD="${MIX_HEAD:-25}" MIX_PUT="${MIX_PUT:-4}" MIX_DELETE="${MIX_DELETE:-1}"
(( MIX_GET + MIX_HEAD + MIX_PUT + MIX_DELETE == 100 )) || die "MIX_* moet samen 100 zijn"

# Grootteklassen (§7.6) en aantal objecten voor get/mixed. Groot genoeg voor betekenisvolle reads;
# voor 'dataset > geheugen' (§7.6) verhoog je OBJECTS_K* naar wat de schijven toelaten.
declare -A SIZE=([K1]=4KiB [K2]=64KiB [K3]=1MiB [K4]=16MiB)
declare -A OBJECTS=([K1]=${OBJECTS_K1:-20000} [K2]=${OBJECTS_K2:-10000} [K3]=${OBJECTS_K3:-2000} [K4]=${OBJECTS_K4:-250})

# Via run-bench.sh als er een Grafana-token is
USE_RUNBENCH=0
if [[ -f "$ROOT/bench.env" ]] && grep -q '^GRAFANA_TOKEN=.' "$ROOT/bench.env"; then
  USE_RUNBENCH=1
else
  warn "geen bench.env met Grafana-token: geen annotaties en geen serversamenvatting in het vergelijkingsdashboard"
fi
mkdir -p "$ROOT/results"

COMMON=(--host="$S3_ENDPOINT" --access-key="$S3_ACCESS_KEY" --secret-key="$S3_SECRET_KEY"
        --lookup=path --concurrent="$CONC")
[[ "${S3_TLS:-0}" == 1 ]] && COMMON+=(--tls)

run() {  # run <testnaam> <rep> <warp-args...>
  local name="$1" rep="$2"; shift 2
  local data="results/${SYSTEM}_${name}_r${rep}"
  local cmd=(warp "$@" "${COMMON[@]}" --benchdata="$data")
  # sleutels niet in logs of annotaties: alleen in de echte aanroep
  local shown; shown="$(printf '%q ' "${cmd[@]}" | sed -E 's/(--(access|secret)-key=)[^ ]+/\1***/g')"
  echo; echo ">>> [$SYSTEM] $name rep $rep"; echo "    $shown"
  (( DRY )) && return 0
  cd "$ROOT"
  if (( USE_RUNBENCH )); then
    ./scripts/run-bench.sh "$SYSTEM" "$name" --rep "$rep" -- "${cmd[@]}" || warn "$name rep $rep: rc=$?"
  else
    { echo "# system=$SYSTEM test=$name rep=$rep start=$(date -Is)"; echo "# $shown"; } > "$data.log"
    "${cmd[@]}" 2>&1 | tee -a "$data.log" || warn "$name rep $rep mislukt"
  fi
}

IFS=, read -ra T_LIST <<<"$TESTS"
IFS=, read -ra S_LIST <<<"$SIZES"
for k in "${S_LIST[@]}"; do [[ -n "${SIZE[$k]:-}" ]] || die "Onbekende grootteklasse: $k"; done

echo "Systeem: $SYSTEM   endpoint(s): $S3_ENDPOINT   warp: $(warp --version 2>/dev/null | head -1 || echo '?')"
echo "Tests: ${T_LIST[*]}   klassen: ${S_LIST[*]}   herhalingen: $REPS   duur: $DURATION   concurrency: $CONC"

for t in "${T_LIST[@]}"; do
  for k in "${S_LIST[@]}"; do
    size="${SIZE[$k]}" objs="${OBJECTS[$k]}"
    case "$t" in
      put)
        for r in $(seq "$REPS"); do run "put-$k-$size-c$CONC" "$r" put --obj.size="$size" --duration="$DURATION"; done ;;
      get)
        for r in $(seq "$REPS"); do run "get-$k-$size-c$CONC" "$r" get --obj.size="$size" --objects="$objs" --duration="$DURATION"; done ;;
      mixed)
        for r in $(seq "$REPS"); do
          run "mixed-$k-$size-c$CONC" "$r" mixed --obj.size="$size" --objects="$objs" --duration="$DURATION" \
            --get-distrib="$MIX_GET" --stat-distrib="$MIX_HEAD" --put-distrib="$MIX_PUT" --delete-distrib="$MIX_DELETE"
        done ;;
      tc6)
        # TC6: casusmix op een vast tempo; geslaagd als er geen fouten zijn. Eén run per klasse.
        run "tc6-$k-$size-${RPS}rps" 1 mixed --obj.size="$size" --objects="$objs" --duration="$TC6_DURATION" \
          --rps-limit="$RPS" --get-distrib="$MIX_GET" --stat-distrib="$MIX_HEAD" --put-distrib="$MIX_PUT" --delete-distrib="$MIX_DELETE" ;;
      *) die "Onbekende test: $t (put, get, mixed, tc6)" ;;
    esac
  done
done

echo
echo "Klaar. Warp-uitvoer: results/${SYSTEM}_*  (opnieuw analyseren: warp analyze results/<bestand>.csv.zst)"
(( USE_RUNBENCH )) && echo "Vergelijking: Grafana → 'Ceph vs SeaweedFS – vergelijking' → Resultaten per test."
