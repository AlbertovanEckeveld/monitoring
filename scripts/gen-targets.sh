#!/usr/bin/env bash
# Genereert de Prometheus-targets uit hosts.md. Draai dit na elke wijziging van een IP.
# Ceph, SeaweedFS en RustFS draaien tegelijk op eigen nodes; het label 'system' volgt uit hosts.md.
#
#   ./scripts/gen-targets.sh
#
# Schrijft (atomair; Prometheus pikt het binnen enkele seconden op, zonder reload):
#   prometheus/targets/storage-nodes.yml   node_exporter op alle storage-nodes (system = ceph|seaweedfs|rustfs)
#   prometheus/targets/ceph-mgr.yml        mgr/prometheus op de eerste twee Ceph-nodes (:9283)
#   prometheus/targets/ceph-exporter.yml   ceph-exporter op alle Ceph-nodes (:9926)
#   prometheus/targets/seaweedfs.yml       master (eerste 3), volume (alle), filer + s3 (eerste) (:9324-9327)
# RustFS pusht zijn metrics zelf (OTLP) naar de otel-collector op de monitoring-VM: geen targets nodig.
#
# Werkt ook S3_ENDPOINT bij in ceph-s3.env, seaweedfs-s3.env en rustfs-s3.env (als die bestaan).
# Daarna op de monitoring-VM (als je dit lokaal draait): de bestanden kopiëren, of git pull.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/lib-hosts.sh"
DIR="$ROOT/prometheus/targets"

write() {  # write <bestand> ; inhoud via stdin
  local tmp; tmp="$(mktemp "$DIR/.gen.XXXXXX")"
  cat > "$tmp"; chmod 644 "$tmp"; mv "$tmp" "$DIR/$1"
}
header() { echo "# GEGENEREERD door scripts/gen-targets.sh uit hosts.md – niet met de hand aanpassen."; echo "# $1"; }

# entries <systeem> <poort> [max] [extra-labels]  -> één target per host, instance = hostnaam
entries() {
  local sys="$1" port="$2" max="${3:-999}" extra="${4:-}" n=0
  while read -r name ip; do
    (( n++ < max )) || break
    printf -- "- targets: ['%s:%s']\n  labels: {system: %s, instance: %s%s}\n" "$ip" "$port" "$sys" "$name" "$extra"
  done < <(hosts_of "$sys")
}

for s in "${SYSTEMS[@]}"; do
  unknown="$(hosts_unknown_of "$s" | tr '\n' ' ')"
  [[ -n "$unknown" ]] && echo "let op: geen IP voor $s-hosts: $unknown(overgeslagen)" >&2
done

{ header "node_exporter op alle storage-nodes"
  for s in "${SYSTEMS[@]}"; do entries "$s" 9100; done
  } | write storage-nodes.yml

{ header "Ceph mgr/prometheus-module (actieve mgr levert data, standby een lege pagina). mgr's staan op de eerste twee Ceph-nodes."
  entries ceph 9283 2; } | write ceph-mgr.yml

{ header "ceph-exporter op elke Ceph-node (per-daemon perf counters: OSD en RGW)"
  entries ceph 9926; } | write ceph-exporter.yml

{ header "SeaweedFS met -metricsPort: master 9324 (eerste 3), volume 9325 (alle), filer 9326 + s3 9327 (eerste)"
  entries seaweedfs 9324 3 ", cluster: sue-poc, component: master"
  entries seaweedfs 9325 999 ", cluster: sue-poc, component: volume"
  entries seaweedfs 9326 1 ", cluster: sue-poc, component: filer"
  entries seaweedfs 9327 1 ", cluster: sue-poc, component: s3"; } | write seaweedfs.yml

# Leeg bestand = geldige lege lijst voor file_sd
for f in storage-nodes ceph-mgr ceph-exporter seaweedfs; do
  grep -q '^- targets' "$DIR/$f.yml" || echo "[]" >> "$DIR/$f.yml"
done

# S3-endpoints in de env-bestanden (sleutels blijven staan)
endpoint() {
  case "$1" in
    ceph)      hosts_of ceph      | head -1 | awk '{print $2":8080"}' ;;             # RGW op de eerste Ceph-node
    seaweedfs) hosts_of seaweedfs | head -1 | awk '{print $2":8333"}' ;;             # weed s3 op de eerste node
    rustfs)    hosts_of rustfs    | awk '{print $2":9000"}' | paste -sd, - ;;        # alle nodes; warp verdeelt
  esac
}
for s in "${SYSTEMS[@]}"; do
  f="$ROOT/$s-s3.env"; e="$(endpoint "$s")"
  [[ -f "$f" && -n "$e" ]] || continue
  sed -i -E "s|^S3_ENDPOINT=.*|S3_ENDPOINT=$e|" "$f"
  echo "$s-s3.env: S3_ENDPOINT=$e"
done

for s in "${SYSTEMS[@]}"; do printf '%-10s %s hosts\n' "$s" "$(hosts_of "$s" | wc -l)"; done
echo "Targets geschreven naar prometheus/targets/."
