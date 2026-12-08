# Ceph vs SeaweedFS vs RustFS – monitoring-stack

Drie object-storage-systemen, elk op eigen nodes, gemeten met dezelfde meetlat. Alleen S3 wordt getest.

| Nodes | Systeem | Installatie |
|---|---|---|
| sue-poc-storage01–04 | Ceph (cephadm, RGW) | `scripts/setup-ceph.sh` |
| sue-poc-storage05–08 | SeaweedFS | handmatig (zie §2) |
| sue-poc-storage09–12 | RustFS (gedistribueerd, EC) | `scripts/setup-rustfs.sh` |
| sue-poc-monitoring | Prometheus, Grafana, Loki, otel-collector, loadgenerator | `scripts/setup-monitoring-vm.sh` |

```
monitoring/
├── hosts.md                    # ENIGE plek met hosts, publieke IP's en systeem per node
├── docker-compose.yml          # monitoring-VM: Prometheus, Grafana, Pushgateway, Loki, otel-collector, node_exporter
├── otel/otel-collector.yml     # ontvangt de OTLP-metrics van RustFS, biedt ze aan op :8889
├── prometheus/
│   ├── prometheus.yml          # scrape-jobs
│   ├── targets/*.yml           # GEGENEREERD door scripts/gen-targets.sh uit hosts.md (live herladen)
│   └── rules/compare.yml       # recording rules per 'system': S3, resources, verhoudingen, opslag
├── grafana/
│   ├── provisioning/           # datasources + dashboard-provider
│   ├── generator/              # bron van de PoC-dashboards: ./grafana/generator/build.sh
│   └── dashboards/
│       ├── vergelijking/       # Ceph vs SeaweedFS vs RustFS: per test (mediaan) en als tijdreeks
│       ├── ceph/               # poc-ceph.json + officiële dashboards (fetch-dashboards.sh)
│       ├── seaweedfs/          # poc-seaweedfs.json + officieel dashboard
│       └── rustfs/             # poc-rustfs.json + officieel dashboard
├── loki/loki.yml
├── nodes/                      # agents voor elke storage-node: node_exporter + Grafana Alloy
│   ├── setup-node.sh           # sudo ./setup-node.sh <ceph|seaweedfs|rustfs> <ip-monitoring-vm>
│   └── set-phase.sh            # systeem-label van de node zetten + agents (her)starten
└── scripts/
    ├── gen-targets.sh          # Prometheus-targets + S3-endpoints uit hosts.md
    ├── setup-monitoring-vm.sh  # monitoring-VM in één keer opzetten
    ├── setup-ceph.sh           # Ceph uitrollen op de Ceph-nodes
    ├── setup-rustfs.sh         # RustFS uitrollen op de RustFS-nodes
    ├── fetch-dashboards.sh     # officiële dashboards ophalen
    ├── bench-rgw.sh            # S3-testmatrix (warp): put/get/mixed/tc6 x K1-K4 x herhalingen
    └── run-bench.sh            # één benchmark + annotatie + serversamenvatting naar Pushgateway
```

## 0. IP's bijhouden: `hosts.md`

Zonder Elastic IP's krijgen de VM's na stop/start nieuwe publieke IP's. Pas dan alleen `hosts.md` aan
(`naam: ip systeem`, onbekend = `?`) en draai:
```bash
./scripts/gen-targets.sh     # schrijft prometheus/targets/*.yml en S3_ENDPOINT in <systeem>-s3.env
```
Draai je dit lokaal, kopieer de wijzigingen daarna naar de monitoring-VM (of `git pull` daar).
Prometheus pikt de targets binnen enkele seconden op. Bij RustFS moet ook `RUSTFS_OBS_ENDPOINT`
mee als het IP van de monitoring-VM verandert: draai dan `setup-rustfs.sh` opnieuw.

Bewuste keuze voor de testfase: alles van buiten (metrics, S3, OTLP) gaat via de **publieke** IP's.
Het verkeer **binnen** een cluster (Ceph-mons, RustFS-nodes onderling) gaat via de private IP's.

**Security group**: tussen de nodes van één cluster alles; van de monitoring-VM naar de nodes 9100
(node_exporter), 9283/9926 (Ceph), 9324–9327 (SeaweedFS), 8080/8333/9000 (S3); van de RustFS-nodes
naar de monitoring-VM 4318 (OTLP).

## 1. Monitoring-VM (is ook de load-generator)

De benchmarks draaien op de monitoring-VM zelf. De node_exporter van deze VM krijgt het label
`system=loadgen`.

```bash
sudo ./scripts/setup-monitoring-vm.sh     # veilig om opnieuw te draaien
```
Dit installeert docker, chrony en fio, maakt `.env`, haalt de dashboards op, genereert de targets,
start de stack (ook de otel-collector), maakt een Grafana-token (`bench.env`) en opent de poorten.
Opties: `--ceph-branch squid`, `--hostname <naam>`, `--skip-dashboards`.

- Grafana: `http://<vm>:3000`, Prometheus: `:9090`, Pushgateway: `:9091`, OTLP: `:4318`
- Controleer in Prometheus onder **Status → Targets** dat alles `UP` is.

## 2. Storage-nodes en systemen

### Agents op elke storage-node
```bash
MON=<publiek-ip-monitoring-vm>
for h in <ip-node> ...; do          # per systeem met het juiste systeem-argument
  scp -r nodes ubuntu@$h:~/ && ssh -t ubuntu@$h "sudo ~/nodes/setup-node.sh rustfs $MON"
done
```
`setup-node.sh` installeert docker en chrony, opent 9100 en 9324-9327 en start node_exporter en Alloy
(logs naar Loki met label `system`).

### Ceph (01–04)
```bash
./scripts/setup-ceph.sh --user ubuntu -i ~/.ssh/<sleutel>.pem
```
Gebruikt alleen de hosts met systeem `ceph` uit `hosts.md`. Bootstrap met `--skip-monitoring-stack`
(poort 9100 blijft van onze node_exporter), mgr op de eerste twee nodes, OSD's op alle lege schijven,
mgr/prometheus en ceph-exporter, RGW op 8080. Schrijft `ceph-s3.env`.

### RustFS (09–12)
```bash
./scripts/setup-rustfs.sh -i ~/.ssh/<sleutel>.pem              # inventaris: laat schijven en plan zien
./scripts/setup-rustfs.sh -i ~/.ssh/<sleutel>.pem --format     # formatteert lege schijven en installeert
```
- Elke node heeft **evenveel lege data-schijven** nodig (extra EBS-volumes). Het script stopt als dat niet zo is.
- Installeert de officiële binary (standaard 1.0.7) als systemd-service, met
  `RUSTFS_VOLUMES=http://sue-poc-storage{09...12}:9000/data/rustfs{1...N}` (één erasure-coded cluster).
- Metrics: RustFS heeft geen `/metrics`-endpoint maar pusht **OTLP** naar de otel-collector op de
  monitoring-VM (`RUSTFS_OBS_ENDPOINT`, elke 5 s). Prometheus scrapet de collector (job `rustfs`).
- EC-pariteit: standaard kiest RustFS zelf (bij 8 schijven meestal EC:4, factor 2). Vastzetten met
  `--parity N`. Het gebruikte schema staat in het RustFS-dashboard; leg het vast in tabel 7.3.
- Schrijft `rustfs-s3.env` met **alle** nodes als endpoint; warp verdeelt de requests zelf (§7.5).

### SeaweedFS (05–08)
Nog handmatig. Start elk component met `-metricsPort`: master 9324 (eerste 3 nodes), volume 9325
(alle), filer 9326 en s3 9327 (eerste node); S3 op 8333. Maak `seaweedfs-s3.env` met
`S3_ENDPOINT=`, `S3_ACCESS_KEY=`, `S3_SECRET_KEY=` en draai `gen-targets.sh`.

### Vergelijken

Let op: de monitoring-VM genereert de load en verwerkt tegelijk de metrics en logs.
Kijk tijdens zware runs in het vergelijkingsdashboard naar de CPU van `loadgen`. Zit die
tegen 100%, dan meet je de load-generator en niet het storagesysteem.

Benchmarks draai je na elkaar (één loadgenerator), dus in de tijdgrafieken is per tijdvak één systeem belast.
Er zijn vier dashboards (onderling gelinkt; Ceph = blauw, SeaweedFS = oranje, RustFS = paars):

| Dashboard | Waarvoor |
|---|---|
| **Ceph vs SeaweedFS vs RustFS – vergelijking** | Per test naast elkaar: req/s, fouten, latency, CPU-cores en geheugen per 1.000 req/s, write amplification, opslagverhouding (TC4), beschikbaarheid en herstel. Mediaan, min en max over de herhalingen. |
| **Ceph – kerncijfers PoC** | Clusterstatus, pools en hun schema, RGW per bewerking, OSD-latency, herstel (degraded/PG's), hosts. |
| **SeaweedFS – kerncijfers PoC** | Master-leader, componenten, S3 p50/p99, filer (H4), volumeservers, under-replicated volumes, CPU/geheugen per component. |
| **RustFS – kerncijfers PoC** | Schijven online/offline, schrijfquorum, EC-schema, capaciteit, S3 per methode/operatie/uitkomst, GET/PUT p50/p99, healing, hosts. |

De PoC-dashboards worden gegenereerd: pas `grafana/generator/*.py` aan en draai `./grafana/generator/build.sh`.

- **Per test**: `run-bench.sh` berekent na elke run de serverkant-gemiddelden over het meetvenster
  (zonder opwarmminuut) en pusht die. Het vergelijkingsdashboard zet die per test naast elkaar.
  Gebruik dus voor alle systemen **dezelfde testnaam**.
- **Annotaties**: elke run is een regio met als tags `system` en `testnaam`.
  Klik een regio aan om in te zoomen op precies die run.
- Latency aan serverkant is het **gemiddelde**: Ceph RGW heeft geen histogram. Percentielen (p99) komen uit warp.
- Fouten: Ceph telt `rgw_failed_req`, SeaweedFS en RustFS HTTP 4xx/5xx. RustFS-requests zijn alleen S3-calls,
  zonder het interne verkeer tussen de nodes.

## 3. Benchmarken

### Alle S3-tests in één keer: `bench-rgw.sh`

Draait de testmatrix uit §7.6–7.8 met warp: `put`, `get`, `mixed` (casusmix) en `tc6` (casusmix op 1.365 req/s),
voor de grootteklassen K1–K4 (4 KiB, 64 KiB, 1 MiB, 16 MiB), met 5 herhalingen. De testnamen zijn voor alle
systemen gelijk, zodat het vergelijkingsdashboard ze naast elkaar zet.

```bash
./scripts/bench-rgw.sh --install-warp                       # eenmalig: bouwt warp (MinIO levert geen binaries meer)
./scripts/bench-rgw.sh ceph --dry-run                       # laat zien wat er gaat draaien
./scripts/bench-rgw.sh ceph                                 # volledige matrix (lang: 3 tests x 4 klassen x 5 x 6 min)
./scripts/bench-rgw.sh ceph --tests mixed --sizes K1,K2 --reps 1 --duration 2m   # snelle proefrun
./scripts/bench-rgw.sh ceph --tests tc6 --sizes K2 --tc6-duration 30m            # TC6
./scripts/bench-rgw.sh rustfs                               # zelfde matrix voor RustFS (en seaweedfs)
```
De casusmix staat standaard op GET 70 / HEAD 25 / PUT 4 / DELETE 1 (95% lezen). Pas die aan met
`MIX_GET`, `MIX_HEAD`, `MIX_PUT` en `MIX_DELETE` en leg de keuze vast in tabel P.2.

**Draai benchmarks op de loadgenerator in de VPC, niet op een laptop.** Vanaf een laptop meet je vooral
de internetverbinding. Bij een proef was de GET-latency 51 ms bij de client tegenover 3 ms in RGW. Voor
functionele tests (s3-tests, policies, lifecycle; fase A) maakt een laptop niet uit, maar dan moet poort
8080 open voor je eigen IP en gaan de sleutels zonder TLS over internet.

### Even belasting: `loadgen/`

Om de dashboards en checks te vullen, niet als officiële meting: ~15 minuten afwisselende S3-belasting.
```bash
./loadgen/ceph.sh                     # of seaweedfs.sh / rustfs.sh
./loadgen/rustfs.sh --duur 30m --concurrent 64
nohup ./loadgen/seaweedfs.sh > /dev/null 2>&1 &    # op de achtergrond, log staat in results/
```
Fasen: put 64KiB → get 64KiB → casusmix 1MiB → casusmix 4KiB op 1.365 req/s. Leest `<systeem>-s3.env`
(zonder `S3_ENDPOINT` worden de nodes uit `hosts.md` gebruikt) en schrijft in bucket `loadgen-<systeem>`.
Met `bench.env` krijgt elke fase een annotatie in Grafana. Aan het eind staat de bijbehorende `checks/`-aanroep.

### Losse runs: `run-bench.sh`

`run-bench.sh` leest `bench.env` (naast `scripts/`) automatisch in. Dat bestand is
gemaakt door `setup-monitoring-vm.sh`. Op de monitoring-VM:

```bash
source ceph-s3.env      # gemaakt door setup-ceph.sh
for rep in 1 2 3 4 5; do
  ./scripts/run-bench.sh ceph put-1MiB-c32 --rep $rep -- \
    warp put --host="$S3_ENDPOINT" --access-key="$S3_ACCESS_KEY" --secret-key="$S3_SECRET_KEY" \
      --obj.size=1MiB --concurrent=32 --duration=5m --benchdata=results/ceph_put-1MiB-c32_r$rep
done
```

Elke run krijgt:
- een **annotatie-regio** in de dashboards,
- een **logbestand** in `results/` en een **serversamenvatting** (`*_server.json`) voor het testlogboek,
- in de Pushgateway: duur, status en de serverkant-gemiddelden (req/s, latency, CPU, geheugen, write amplification, ...).

Opties: `--rep N` (herhaling; elke herhaling blijft apart bewaard) en `--warmup SEC` (standaard 60 s niet meetellen).
Piekt de CPU van de loadgenerator boven 90%, dan geeft het script een waarschuwing: markeer die run (§7.8).

De samenvatting van warp wordt niet automatisch geparsed: het outputformaat verschilt per warp-versie. Gebruik `warp analyze results/<bestand>.csv.zst` en bewaar de output.
