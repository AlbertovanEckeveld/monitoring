#!/usr/bin/env bash
# ~15 min S3-belasting op rustfs. Opties: zie loadgen.sh --help
exec "$(dirname "$0")/loadgen.sh" rustfs "$@"
