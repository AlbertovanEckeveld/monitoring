# Hosts van de PoC

Enige plek waar IP's staan. Formaat per regel: `naam: publiek-ip systeem`.
Onbekend IP: `?` (die host wordt overgeslagen).
Na een wijziging (bv. nieuwe IP's na stop/start): `./scripts/gen-targets.sh` en de targets voor
Prometheus, en het S3-endpoint in `<systeem>-s3.env`, zijn bijgewerkt.

sue-poc-monitoring: 51.21.199.32 monitoring

sue-poc-storage01: 56.228.32.142 ceph
sue-poc-storage02: 16.171.40.75 ceph
sue-poc-storage03: 51.21.199.20 ceph
sue-poc-storage04: 16.171.5.170 ceph

sue-poc-storage05: 13.62.99.46 seaweedfs
sue-poc-storage06: 13.60.163.227 seaweedfs
sue-poc-storage07: 51.21.195.166 seaweedfs
sue-poc-storage08: 16.171.166.128 seaweedfs

sue-poc-storage09: 13.60.162.118 rustfs
sue-poc-storage10: 13.62.101.182 rustfs
sue-poc-storage11: 16.171.22.143 rustfs
sue-poc-storage12: 13.60.85.2 rustfs

## Notities

```bash
./scripts/bench-rgw.sh --install-warp
./scripts/bench-rgw.sh ceph --tests mixed --sizes K1,K2 --reps 1 --duration 2m   # proefrun
./scripts/bench-rgw.sh ceph         # volledige matrix
```
