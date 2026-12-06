#!/usr/bin/env bash
# Genereert de PoC-dashboards naar grafana/dashboards/. Alleen python3 nodig.
# Pas de dashboards hier aan (niet in de JSON): dan blijven kleuren en queries consistent.
#
#   ./grafana/generator/build.sh
set -euo pipefail
G="$(cd "$(dirname "$0")" && pwd)"
D="$G/../dashboards"
cd "$G"
python3 gen_compare.py   "$D/vergelijking/ceph-vs-seaweedfs.json"
python3 gen_ceph.py      "$D/ceph/poc-ceph.json"
python3 gen_seaweedfs.py "$D/seaweedfs/poc-seaweedfs.json"
mkdir -p "$D/rustfs"
python3 gen_rustfs.py    "$D/rustfs/poc-rustfs.json"
echo "Dashboards geschreven naar grafana/dashboards/ (Grafana pikt ze binnen 30 s op)."
