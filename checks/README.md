# Checks per opslagsysteem

Eén script per systeem. Elk script vraagt Prometheus uit en geeft per meetpunt een oordeel:
**OK**, **WAARSCHUWING**, **FOUT** of **INFO** (meetwaarde zonder norm). Alleen Python 3.9+ nodig, geen pakketten.

| Script | Systeem | Nodes |
|---|---|---|
| `ceph_check.py` | Ceph (RGW, OSD's, mons, PG's) | storage01-04 |
| `seaweedfs_check.py` | SeaweedFS (master, volume, filer + S3) | storage05-08 |
| `rustfs_check.py` | RustFS (erasure sets, schijven, quorum) | storage09-12 |
| `promcheck.py` | gedeelde code: Prometheus-client, oordelen, uitvoer, node_exporter-checks | – |

## Gebruik

```bash
./checks/ceph_check.py                                    # laatste uur (bv. vóór een benchmark)
./checks/seaweedfs_check.py --van 14:00 --tot 15:30       # rond een benchmark-run (tijd in Europe/Amsterdam)
./checks/rustfs_check.py --van '2026-12-07 14:00' --tot '2026-12-07 15:30'
./checks/rustfs_check.py --laatste 6h --json > rustfs.json
```

Opties: `--prom` (of `PROM_URL`), `--laatste 30m|6h|1d`, `--van/--tot`, `--tz`, `--nodes 4`, `--min-rps 1`, `--json`, `--no-color`.

Exitcode: `0` alles OK/INFO, `1` waarschuwing, `2` fout, `3` Prometheus niet bereikbaar.
Handig in een benchmarkscript: `./checks/rustfs_check.py --laatste 5m || exit 1`.

## Wat er gemeten wordt

- **Gezondheid**: de stand aan het eind van het tijdvak, met het bereik (min-max) binnen het tijdvak.
- **Fouten / herstel in het tijdvak**: tellers over het hele tijdvak en de slechtste waarde (TC7, H6).
- **Capaciteit (TC4)**: gebruik en opslagverhouding ruw/logisch (pas zinvol boven 100 MB data).
- **S3-prestaties, resources, efficiëntie**: alleen over de momenten mét S3-belasting (> `--min-rps`),
  zodat stille minuten het gemiddelde niet drukken. Geen belasting in het tijdvak = INFO "geen S3-belasting".
- **Meetkwaliteit**: loadgenerator-CPU > 90% = je meet de loadgenerator (§7.8).

De queries gebruiken dezelfde definities als `prometheus/rules/compare.yml`, maar rechtstreeks op de ruwe metrics,
zodat ze ook werken op data van vóór een wijziging in de rules. RustFS exporteert elke 30 s: daar is het
rate-venster 90 s in plaats van 1 min.

## Grenzen aanpassen

Elke check staat als één regel `Check(...)` in het script van het systeem, met een oordeel zoals
`at_most(0.75, 0.85)` (OK tot 75%, WAARSCHUWING tot 85%, daarboven FOUT) of `between(1.7, 3.0)`.
