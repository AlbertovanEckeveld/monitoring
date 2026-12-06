#!/usr/bin/env bash
# Rol RustFS (gedistribueerd, erasure coding) uit op de RustFS-nodes uit hosts.md (systeem 'rustfs').
# Draai vanaf je laptop of de monitoring-VM: alles gaat via SSH (met sudo). Veilig om opnieuw te draaien.
#
#   ./scripts/setup-rustfs.sh [opties]            # eerst zonder --format: laat zien wat er gebeurt
#   ./scripts/setup-rustfs.sh --format [opties]   # formatteert de lege schijven en installeert
#
# Opties:
#   --user NAAM       SSH-gebruiker met sudo (standaard: $SSH_USER, anders ubuntu)
#   -i BESTAND        SSH-sleutel
#   --version VER     RustFS-release (standaard: 1.0.7)
#   --parity N        EC-pariteit (RUSTFS_STORAGE_CLASS_STANDARD=EC:N). Standaard: RustFS kiest zelf
#                     (bij 8 schijven in één set meestal EC:4 = factor 2). Leg de keuze vast (§7.5).
#   --format          lege schijven (geen partities, geen filesystem, niet gemount) formatteren als XFS
#
# Voorwaarden:
#   - elke node heeft evenveel lege data-schijven (extra EBS-volumes), minstens 1
#   - de security group laat verkeer tussen de RustFS-nodes toe (9000), en van de nodes naar de
#     monitoring-VM op 4318 (OTLP-metrics)
#   - op de monitoring-VM draait de otel-collector (docker compose up -d)
#
# Wat het doet:
#   1. per node: private IP, hostname = naam uit hosts.md, /etc/hosts met de private IP's van de
#      RustFS-nodes (verkeer tussen de nodes blijft binnen de VPC), schijven inventariseren
#   2. (--format) lege schijven als XFS op /data/rustfsN, in fstab op LABEL
#   3. RustFS-binary installeren (GitHub-release), gebruiker 'rustfs', systemd-unit en /etc/default/rustfs
#      met RUSTFS_VOLUMES=http://<node>{a...b}:9000/data/rustfs{1...N} en OTLP naar de monitoring-VM
#   4. alle nodes starten, wachten tot het cluster gereed is
#   5. rustfs-s3.env schrijven (alle publieke endpoints + sleutels voor warp)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/lib-hosts.sh"
SSH_USER="${SSH_USER:-ubuntu}" SSH_KEY="" VERSION="1.0.7" PARITY="" FORMAT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --user)    SSH_USER="$2"; shift 2 ;;
    -i)        SSH_KEY="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --parity)  PARITY="$2"; shift 2 ;;
    --format)  FORMAT=1; shift ;;
    -h|--help) sed -n '2,29p' "$0"; exit 0 ;;
    *) echo "Onbekende optie: $1" >&2; exit 1 ;;
  esac
done

log()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWAARSCHUWING: %s\033[0m\n' "$*" >&2; }
die()  { echo "FOUT: $*" >&2; exit 1; }

SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10)
[[ -n "$SSH_KEY" ]] && SSH_OPTS+=(-i "$SSH_KEY")
rsh() {  # rsh <ip> <script> [args...]: bash-script als root op een node
  local ip="$1" script="$2"; shift 2
  ssh "${SSH_OPTS[@]}" "$SSH_USER@$ip" "sudo bash -s -- $(printf '%q ' "$@")" <<<"$script"
}

# ------------------------------------------------------------------ hosts
NAMES=() PUB=()
while read -r n ip; do NAMES+=("$n"); PUB+=("$ip"); done < <(hosts_of rustfs)
(( ${#NAMES[@]} >= 4 )) || die "minstens 4 RustFS-nodes met IP nodig in hosts.md, gevonden: ${#NAMES[@]}"

# RUSTFS_VOLUMES met ellipsis: namen moeten <prefix><oplopend nummer> zijn, zonder gaten
PREFIX="$(sed -E 's/[0-9]+$//' <<<"${NAMES[0]}")"
FIRST="$(sed -E 's/^.*[^0-9]//' <<<"${NAMES[0]}")" LAST="$(sed -E 's/^.*[^0-9]//' <<<"${NAMES[-1]}")"
for i in "${!NAMES[@]}"; do
  want="$(printf "%s%0${#FIRST}d" "$PREFIX" $((10#$FIRST + i)))"
  [[ "${NAMES[$i]}" == "$want" ]] || die "RustFS-hostnamen moeten oplopend zijn zonder gaten (verwacht $want, gevonden ${NAMES[$i]})"
done

# ------------------------------------------------------------------ 1. inventaris
INSPECT=$(cat <<'EOS'
set -euo pipefail
root_disk="$(lsblk -no PKNAME "$(findmnt -no SOURCE /)" | head -1)"
ready=0
for d in /data/rustfs[0-9]*; do [[ -d "$d" ]] && mountpoint -q "$d" && ready=$((ready+1)); done
free=()
for d in $(lsblk -dn -o NAME,TYPE | awk '$2=="disk"{print $1}'); do
  [[ "$d" == "$root_disk" ]] && continue
  [[ -n "$(lsblk -n -o NAME "/dev/$d" | tail -n +2)" ]] && continue          # heeft partities
  findmnt -rn -S "/dev/$d" >/dev/null && continue                              # gemount
  fs="$(blkid -p -o value -s TYPE "/dev/$d" 2>/dev/null || true)"
  if [[ -n "$fs" ]]; then
    [[ "$(blkid -o value -s LABEL "/dev/$d" 2>/dev/null)" == rustfs* ]] || echo "SKIP=$d($fs)"
    continue
  fi
  free+=("$d:$(lsblk -dn -o SIZE "/dev/$d" | tr -d ' ')")
done
echo "PRIV=$(ip -4 -o route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
echo "READY=$ready"
echo "FREE=${free[*]:-}"
EOS
)

log "1/5 Nodes inventariseren"
PRIV=() READY=() FREE=()
for i in "${!NAMES[@]}"; do
  out="$(rsh "${PUB[$i]}" "$INSPECT")" || die "SSH naar ${NAMES[$i]} (${PUB[$i]}) mislukt"
  PRIV+=("$(sed -n 's/^PRIV=//p' <<<"$out")")
  READY+=("$(sed -n 's/^READY=//p' <<<"$out")")
  FREE+=("$(sed -n 's/^FREE=//p' <<<"$out")")
  skip="$(sed -n 's/^SKIP=//p' <<<"$out" | tr '\n' ' ')"
  printf '  %-20s publiek %-16s privé %-15s klaar: %s  leeg: %s\n' "${NAMES[$i]}" "${PUB[$i]}" "${PRIV[$i]}" "${READY[$i]}" "${FREE[$i]:-geen}"
  [[ -n "$skip" ]] && warn "${NAMES[$i]}: schijven met een ander filesystem worden niet aangeraakt: $skip"
done

# Aantal schijven per node: overal gelijk (RustFS eist een symmetrische opstelling)
NDISK=""
for i in "${!NAMES[@]}"; do
  n=$(( READY[i] + $(wc -w <<<"${FREE[$i]}") ))
  (( n >= 1 )) || die "${NAMES[$i]} heeft geen lege data-schijf. Koppel een EBS-volume (zelfde grootte als bij de andere nodes) en draai opnieuw."
  [[ -z "$NDISK" ]] && NDISK=$n
  (( n == NDISK )) || die "ongelijk aantal schijven: ${NAMES[0]} heeft $NDISK, ${NAMES[$i]} heeft $n. Maak dit gelijk."
done
TOTAL=$(( NDISK * ${#NAMES[@]} ))
VOLUMES="http://${PREFIX}{${FIRST}...${LAST}}:9000/data/rustfs{1...${NDISK}}"
echo "  -> ${#NAMES[@]} nodes x $NDISK schijven = $TOTAL schijven"
echo "  -> RUSTFS_VOLUMES=$VOLUMES"

NEED_FORMAT=0
for i in "${!NAMES[@]}"; do (( READY[i] < NDISK )) && NEED_FORMAT=1; done
if (( NEED_FORMAT && ! FORMAT )); then
  echo
  echo "Er moeten nog schijven geformatteerd worden (de schijven onder 'leeg' hierboven; ALLE data erop verdwijnt)."
  echo "Klopt het overzicht? Draai dan opnieuw met --format."
  exit 0
fi

# ------------------------------------------------------------------ 2+3. voorbereiden en installeren
MON="$(hosts_of monitoring | awk 'NR==1{print $2}')"
[[ -n "$MON" ]] || die "geen IP voor sue-poc-monitoring in hosts.md (nodig voor de OTLP-metrics)"
HOSTS_LINES=()
for i in "${!NAMES[@]}"; do HOSTS_LINES+=("${PRIV[$i]} ${NAMES[$i]}"); done

# Sleutels: hergebruiken als rustfs-s3.env al bestaat, anders nieuw
ENV_FILE="$ROOT/rustfs-s3.env"
if [[ -f "$ENV_FILE" ]]; then
  AK="$(sed -n 's/^S3_ACCESS_KEY=//p' "$ENV_FILE")" SK="$(sed -n 's/^S3_SECRET_KEY=//p' "$ENV_FILE")"
fi
[[ -n "${AK:-}" ]] || AK="bench$(openssl rand -hex 6)"
[[ -n "${SK:-}" ]] || SK="$(openssl rand -base64 30 | tr -d '/+=' | cut -c1-32)"

PREP=$(cat <<'EOS'
set -euo pipefail
NAME="$1" NDISK="$2" FREE="$3" VERSION="$4" VOLUMES="$5" MON="$6" AK="$7" SK="$8" PARITY="$9"; shift 9

# hostname (RustFS herkent zichzelf in RUSTFS_VOLUMES aan de hostnaam)
if [[ "$(hostname -s)" != "$NAME" ]]; then
  hostnamectl set-hostname "$NAME"
  [[ -d /etc/cloud/cloud.cfg.d ]] && echo 'preserve_hostname: true' > /etc/cloud/cloud.cfg.d/99-poc-hostname.cfg
fi
sed -i '/^# BEGIN rustfs-poc/,/^# END rustfs-poc/d' /etc/hosts
{ echo '# BEGIN rustfs-poc'; printf '%s\n' "$@"; echo '# END rustfs-poc'; } >> /etc/hosts

need=()
command -v unzip >/dev/null || need+=(unzip)
command -v mkfs.xfs >/dev/null || need+=(xfsprogs)
command -v curl >/dev/null || need+=(curl)
command -v chronyc >/dev/null || need+=(chrony)
if (( ${#need[@]} )); then
  if command -v apt-get >/dev/null; then apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need[@]}"
  else dnf install -y -q "${need[@]}"; fi
fi
systemctl enable --now chrony 2>/dev/null || systemctl enable --now chronyd 2>/dev/null || true

# schijven: /data/rustfs1..N, XFS, fstab op LABEL (nvme-namen kunnen wisselen na een reboot)
i=0
for d in /data/rustfs[0-9]*; do [[ -d "$d" ]] && mountpoint -q "$d" && i=$((i+1)); done
for entry in $FREE; do
  (( i < NDISK )) || break
  dev="/dev/${entry%%:*}"; i=$((i+1)); lbl="rustfs$i"
  [[ -z "$(blkid -p -o value -s TYPE "$dev" 2>/dev/null || true)" ]] || { echo "overgeslagen: $dev is niet leeg" >&2; continue; }
  mkfs.xfs -q -f -L "$lbl" "$dev"
  mkdir -p "/data/$lbl"
  grep -q "^LABEL=$lbl " /etc/fstab || echo "LABEL=$lbl /data/$lbl xfs defaults,noatime,nofail 0 2" >> /etc/fstab
  mount "/data/$lbl"
  echo "$dev -> /data/$lbl"
done
systemctl daemon-reload

# binary
if ! /usr/local/bin/rustfs --version 2>/dev/null | grep -q "$VERSION"; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/r.zip" "https://github.com/rustfs/rustfs/releases/download/$VERSION/rustfs-linux-x86_64-gnu-v$VERSION.zip"
  unzip -q -o "$tmp/r.zip" -d "$tmp/x"
  bin="$(find "$tmp/x" -type f -name rustfs | head -1)"
  [[ -n "$bin" ]] || { echo "geen rustfs-binary in de zip" >&2; exit 1; }
  install -m 755 "$bin" /usr/local/bin/rustfs
  rm -rf "$tmp"
fi
/usr/local/bin/rustfs --version | head -1

id rustfs >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin rustfs
mkdir -p /opt/rustfs /var/log/rustfs
chown -R rustfs:rustfs /data/rustfs* /opt/rustfs /var/log/rustfs

umask 027
cat > /etc/default/rustfs <<EOF
# Beheerd door scripts/setup-rustfs.sh
RUSTFS_VOLUMES="$VOLUMES"
RUSTFS_ADDRESS=0.0.0.0:9000
RUSTFS_CONSOLE_ENABLE=true
RUSTFS_CONSOLE_ADDRESS=0.0.0.0:9001
RUSTFS_ACCESS_KEY=$AK
RUSTFS_SECRET_KEY=$SK
${PARITY:+RUSTFS_STORAGE_CLASS_STANDARD=EC:$PARITY}
# Metrics via OTLP naar de otel-collector op de monitoring-VM (elke 5 s, standaard 30 s)
RUSTFS_OBS_ENDPOINT=http://$MON:4318
RUSTFS_OBS_METER_INTERVAL=5
RUSTFS_METRICS_NODE_INTERVAL=5
RUSTFS_METRICS_CLUSTER_INTERVAL=15
RUSTFS_OBS_LOGGER_LEVEL=info
OTEL_RESOURCE_ATTRIBUTES=rustfs.cluster.id=sue-poc-rustfs,host.name=$NAME
EOF
chown root:rustfs /etc/default/rustfs; chmod 640 /etc/default/rustfs

cat > /etc/systemd/system/rustfs.service <<'EOF'
# Gebaseerd op deploy/build/rustfs.service uit de RustFS-repo
[Unit]
Description=RustFS Object Storage Server
After=network-online.target
Wants=network-online.target
[Service]
Type=notify
NotifyAccess=main
User=rustfs
Group=rustfs
WorkingDirectory=/opt/rustfs
EnvironmentFile=/etc/default/rustfs
ExecStart=/usr/local/bin/rustfs server
StandardOutput=journal
StandardError=journal
LimitNOFILE=1048576
TasksMax=infinity
Restart=always
RestartSec=10s
TimeoutStartSec=300s
TimeoutStopSec=45s
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/data /var/log/rustfs /opt/rustfs
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable rustfs >/dev/null 2>&1

# Firewall (als die actief is): S3 9000, console 9001
if systemctl is-active -q firewalld 2>/dev/null; then
  for p in 9000 9001; do firewall-cmd -q --permanent --add-port="$p/tcp"; done; firewall-cmd -q --reload
elif command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then
  ufw allow 9000/tcp >/dev/null; ufw allow 9001/tcp >/dev/null
fi
echo "$NAME: voorbereid"
EOS
)

log "2/5 Schijven en installatie (RustFS $VERSION)"
for i in "${!NAMES[@]}"; do
  echo "-- ${NAMES[$i]}"
  rsh "${PUB[$i]}" "$PREP" "${NAMES[$i]}" "$NDISK" "${FREE[$i]}" "$VERSION" "$VOLUMES" "$MON" "$AK" "$SK" "$PARITY" "${HOSTS_LINES[@]}"
done

# ------------------------------------------------------------------ 4. starten
log "3/5 Starten (alle nodes tegelijk; ze wachten op elkaar)"
pids=()
for i in "${!NAMES[@]}"; do
  rsh "${PUB[$i]}" 'systemctl restart --no-block rustfs' & pids+=($!)
done
wait "${pids[@]}"

log "4/5 Wachten tot het cluster gereed is (max. 5 min)"
ok=0
for _ in $(seq 60); do
  if rsh "${PUB[0]}" 'curl -fsS -o /dev/null -m 3 http://localhost:9000/health/ready' 2>/dev/null; then ok=1; break; fi
  sleep 5
done
if (( ! ok )); then
  warn "cluster niet gereed. Logs: ssh ${NAMES[0]} 'sudo journalctl -u rustfs -n 50'"
  exit 1
fi
for i in "${!NAMES[@]}"; do
  printf '  %-20s %s\n' "${NAMES[$i]}" "$(rsh "${PUB[$i]}" 'systemctl is-active rustfs; curl -s -o /dev/null -w "live=%{http_code}" -m 3 http://localhost:9000/health/live' | tr '\n' ' ')"
done

# ------------------------------------------------------------------ 5. S3-gegevens
log "5/5 rustfs-s3.env"
EP="$(for ip in "${PUB[@]}"; do printf '%s:9000,' "$ip"; done)"
( umask 077; printf 'S3_ENDPOINT=%s\nS3_ACCESS_KEY=%s\nS3_SECRET_KEY=%s\n' "${EP%,}" "$AK" "$SK" > "$ENV_FILE" )
echo "S3-gegevens voor warp: $ENV_FILE (niet in git). warp verdeelt de requests over alle nodes."
cat <<EOF

Klaar. Controleer:
  - console:     http://${PUB[0]}:9001  (sleutels in rustfs-s3.env)
  - metrics:     op de monitoring-VM: curl -s localhost:8889/metrics | grep -c '^rustfs_'
  - Grafana:     'RustFS – kerncijfers PoC'
  - EC-schema:   in het dashboard (pariteit per erasure set), leg het vast in tabel 7.3
EOF
