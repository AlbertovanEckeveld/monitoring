# Hosts van de PoC

Enige plek waar IP's staan. Formaat per regel: `naam: prive-ip systeem`.
Onbekend IP: `?` (die host wordt overgeslagen).
Na een wijziging (bv. nieuwe IP's na stop/start): `./scripts/gen-targets.sh` en de targets voor
Prometheus, en het S3-endpoint in `<systeem>-s3.env`, zijn bijgewerkt.

sue-poc-monitoring: 16.171.139.150 monitoring

sue-poc-storage01: 172.31.46.179 ceph
sue-poc-storage02: 172.31.33.90 ceph
sue-poc-storage03: 172.31.33.88 ceph
sue-poc-storage04: 172.31.32.222 ceph

sue-poc-storage05: 172.31.33.6 seaweedfs
sue-poc-storage06: 172.31.36.218 seaweedfs
sue-poc-storage07: 172.31.35.229 seaweedfs
sue-poc-storage08: 172.31.36.197 seaweedfs

sue-poc-storage09: 172.31.37.91 rustfs
sue-poc-storage10: 172.31.44.245 rustfs
sue-poc-storage11: 172.31.46.163 rustfs
sue-poc-storage12: 172.31.39.85 rustfs

## Notities

```bash
./scripts/bench-rgw.sh --install-warp
./scripts/bench-rgw.sh ceph --tests mixed --sizes K1,K2 --reps 1 --duration 2m   # proefrun
./scripts/bench-rgw.sh ceph         # volledige matrix
```
