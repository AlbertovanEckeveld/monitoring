# shellcheck shell=bash
# Leest hosts.md: regels "naam: publiek-ip systeem". Wordt gesourced door de andere scripts.
#
#   hosts_of <systeem>          -> "naam ip" per regel, alleen hosts met bekend IP
#   hosts_unknown_of <systeem>  -> namen van hosts met IP '?'

HOSTS_FILE="${HOSTS_FILE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/hosts.md}"
SYSTEMS=(ceph seaweedfs rustfs)

_hosts_awk() {  # _hosts_awk <systeem> <known|unknown>
  [[ -f "$HOSTS_FILE" ]] || { echo "Niet gevonden: $HOSTS_FILE" >&2; return 1; }
  tr -d '\r`' < "$HOSTS_FILE" | awk -v s="$1" -v want="$2" '
    $1 ~ /^[A-Za-z0-9._-]+:$/ && NF >= 3 && $3 == s {
      n = $1; sub(/:$/, "", n)
      if (want == "known"   && $2 != "?") print n, $2
      if (want == "unknown" && $2 == "?") print n
    }'
}
hosts_of()         { _hosts_awk "$1" known; }
hosts_unknown_of() { _hosts_awk "$1" unknown; }
