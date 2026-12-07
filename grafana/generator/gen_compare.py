"""Vergelijkingsdashboard: Ceph vs SeaweedFS vs RustFS (per test en als tijdreeks)."""
import sys
from lib import *

T = 'test=~"$test"'
S = f'system=~"{SYSTEMS}"'

templ = [{
    "type": "query", "name": "test", "label": "Test", "datasource": DS,
    "query": {"query": "label_values(bench_run_success, test)", "refId": "PrometheusVariableQueryEditor-VariableQuery", "qryType": 1},
    "definition": "label_values(bench_run_success, test)", "multi": True, "includeAll": True, "allValue": ".*",
    "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "refresh": 2, "sort": 1, "regex": "",
    "options": [], "hide": 0,
}]

d = Dash("storage-compare", "Ceph vs SeaweedFS vs RustFS – vergelijking", ["storage-benchmark", "vergelijking"],
         "PoC hoofdstuk 7: Ceph, SeaweedFS en RustFS onder gelijke omstandigheden. Per test (Pushgateway) en als tijdreeks.",
         links=LINKS, templating=templ, annotations=runs_annotation(), time="now-24h")

d.add(text("Zo lees je dit dashboard", """
Ceph (storage01-04), SeaweedFS (05-08) en RustFS (09-12) draaien **tegelijk op eigen nodes** met hetzelfde instancetype. Benchmarks draai je **na elkaar** (één loadgenerator), dus in een tijdgrafiek is per tijdvak één systeem belast.

* **Per test** (bovenste blokken) staat de eerlijke vergelijking: `run-bench.sh` berekent na elke run de gemiddelden over het meetvenster (zonder opwarmminuut) en zet die in de Pushgateway. Bij meerdere herhalingen (`--rep N`) zie je de **mediaan**, met min en max als spreiding (§7.8). Gebruik voor alle systemen dezelfde testnaam.
* **Tijdreeksen**: klik op een oranje regio (een benchmark-run) en zoom in.
* Ceph = <span style="color:#1F78C1">**blauw**</span>, SeaweedFS = <span style="color:#FF9830">**oranje**</span>, RustFS = <span style="color:#A352CC">**paars**</span>, loadgenerator = grijs.
* Zit de **loadgen-CPU** boven 90%, dan meet je de loadgenerator en niet het opslagsysteem: markeer de run (§7.8).
"""), 24, 5)

# ------------------------------------------------------------------ per test
d.row("Per test (serverkant, mediaan over herhalingen)")


def q(metric, agg="quantile", extra=""):
    sel = f'{metric}{{{T}{extra}}}'
    if agg == "quantile":
        return f"quantile by (system, test) (0.5, {sel})"
    return f"{agg} by (system, test) ({sel})"


cols = [  # (kolomnaam, query, unit, decimals)
    ("runs", q("bench_run_success", "count"), "none", 0),
    ("geslaagd", q("bench_run_success", "min"), "none", 0),
    ("req/s (mediaan)", q("bench_srv_requests_per_second"), "reqps", 0),
    ("req/s min", q("bench_srv_requests_per_second", "min"), "reqps", 0),
    ("req/s max", q("bench_srv_requests_per_second", "max"), "reqps", 0),
    ("fouten", q("bench_srv_error_ratio"), "percentunit", 2),
    ("GET-latency gem.", q("bench_srv_latency_avg_seconds", extra=',op="GET"'), "s", 1),
    ("PUT-latency gem.", q("bench_srv_latency_avg_seconds", extra=',op="PUT"'), "s", 1),
    ("S3 in", q("bench_srv_s3_bytes_per_second", extra=',direction="in"'), "Bps", 1),
    ("S3 uit", q("bench_srv_s3_bytes_per_second", extra=',direction="out"'), "Bps", 1),
    ("CPU-cores", q("bench_srv_cpu_cores_used"), "none", 2),
    ("cores / 1k req/s", q("bench_srv_cpu_cores_per_1k_rps"), "none", 2),
    ("geheugen", q("bench_srv_memory_used_bytes"), "bytes", 1),
    ("GiB / 1k req/s", q("bench_srv_memory_gib_per_1k_rps"), "none", 2),
    ("write-ampl.", q("bench_srv_write_amplification"), "none", 2),
    ("drukste schijf", q("bench_srv_disk_io_utilisation_max", "max"), "percentunit", 0),
    ("loadgen-CPU max", q("bench_loadgen_cpu_utilisation_max", "max"), "percentunit", 0),
]
rename, order, overrides = {}, {"test": 0, "system": 1}, []
for i, (name, _, unit, dec) in enumerate(cols):
    key = f"Value #{chr(65 + i)}"
    rename[key], order[key] = name, i + 2
    overrides.append(col(name, unit, dec))
overrides += [
    col("geslaagd", extra=[
        {"id": "mappings", "value": [{"type": "value", "options": {"1": {"text": "✔", "color": "green", "index": 0},
                                                                   "0": {"text": "✘", "color": "red", "index": 1}}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-text"}}]),
    col("loadgen-CPU max", extra=[{"id": "thresholds", "value": color_steps("green", 0.75, "orange", 0.9, "red")},
                                  {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]),
    col("drukste schijf", extra=[{"id": "thresholds", "value": color_steps("green", 0.8, "orange", 0.95, "red")},
                                 {"id": "custom.cellOptions", "value": {"type": "color-text"}}]),
    col("system", extra=[
        {"id": "mappings", "value": [{"type": "value", "options": {
            k: {"color": COLORS[k], "index": i} for i, k in enumerate(["ceph", "seaweedfs", "rustfs"])}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-text"}}]),
]
d.add(table("Resultaten per test", [tgt(c[1], instant=True, fmt="table") for c in cols],
            "Gemiddelden over het meetvenster van elke run (uit run-bench.sh), daarna mediaan/min/max over de herhalingen. "
            "Latency = gemiddelde serverlatency; percentielen staan in de uitvoer van warp. "
            "Fouten: Ceph rgw_failed_req, SeaweedFS en RustFS HTTP 4xx+5xx. Write-ampl. = schijf-bytes / S3-payload in.",
            transformations=[{"id": "merge", "options": {}},
                             {"id": "organize", "options": {"excludeByName": {"Time": True}, "indexByName": order, "renameByName": rename}},
                             {"id": "sortBy", "options": {"sort": [{"field": "test"}]}}],
            overrides=overrides), 24, 10)

for title, m, extra, unit, dec, desc in [
    ("Requests/s (mediaan)", "bench_srv_requests_per_second", "", "reqps", 0, "Hoger is beter."),
    ("CPU-cores per 1.000 req/s", "bench_srv_cpu_cores_per_1k_rps", "", "none", 2, "Lager is zuiniger (H1). Input voor hoofdstuk 10."),
    ("Geheugen (GiB) per 1.000 req/s", "bench_srv_memory_gib_per_1k_rps", "", "none", 2, "Lager is zuiniger (H1). Input voor hoofdstuk 10."),
    ("GET-latency gemiddeld (server)", "bench_srv_latency_avg_seconds", ',op="GET"', "s", 1, "Lager is beter. H2: SeaweedFS relatief goed bij kleine objecten."),
    ("PUT-latency gemiddeld (server)", "bench_srv_latency_avg_seconds", ',op="PUT"', "s", 1, "Lager is beter."),
    ("Write amplification", "bench_srv_write_amplification", "", "none", 2,
     "Schijf-bytes / S3-payload in. Verwacht: Ceph EC 4+2 ≈ 1,5 (replica 3 ≈ 3); SeaweedFS 001 ≈ 2; "
     "RustFS volgens EC-pariteit (EC:4 op 8 schijven ≈ 2). Alleen zinvol bij schrijftests."),
]:
    d.add(barchart(title, q(m, extra=extra), unit, desc, dec), 8, 9)

d.add(table("Alle runs", [
    tgt(f"max by (system, test, rep) (bench_run_end_timestamp_seconds{{{T}}}) * 1000", instant=True, fmt="table"),
    tgt(f"max by (system, test, rep) (bench_run_duration_seconds{{{T}}})", instant=True, fmt="table"),
    tgt(f"max by (system, test, rep) (bench_run_warmup_seconds{{{T}}})", instant=True, fmt="table"),
    tgt(f"min by (system, test, rep) (bench_run_success{{{T}}})", instant=True, fmt="table")],
    "Voor het testlogboek: elke run met eindtijd, duur, opwarmtijd en status.",
    [{"id": "merge", "options": {}},
     {"id": "organize", "options": {"excludeByName": {"Time": True},
                                    "renameByName": {"Value #A": "einde", "Value #B": "duur", "Value #C": "warmup", "Value #D": "status"}}},
     {"id": "sortBy", "options": {"sort": [{"field": "einde", "desc": True}]}}],
    [col("einde", "dateTimeAsIso"), col("duur", "s"), col("warmup", "s"),
     col("status", extra=[
         {"id": "mappings", "value": [{"type": "value", "options": {"1": {"text": "OK", "color": "green", "index": 0},
                                                                    "0": {"text": "MISLUKT", "color": "red", "index": 1}}}]},
         {"id": "custom.cellOptions", "value": {"type": "color-text"}}])]), 24, 8)

# ------------------------------------------------------------------ S3
d.row("S3-laag (serverkant) – tijdreeksen")
d.add(ts("S3-requests/s", tgt(f"system:s3_requests:rate30s{{{S}}}", "{{system}}"), "reqps",
         "Alle S3-requests aan de gateway (RGW / weed s3 / RustFS; bij RustFS zonder het interne verkeer). TC6: 1.365 req/s.",
         thresholds=[{"color": "transparent", "value": None}, {"color": "green", "value": 1365}]), 8)
d.add(ts("S3-requests/s per bewerking", tgt(f'system:s3_requests_by_op:rate30s{{{S}}} > 0', "{{system}} {{op}}"), "reqps",
         "HEAD telt bij alle systemen onder GET."), 8)
d.add(ts("Foutpercentage", tgt(f"system:s3_error:ratio{{{S}}}", "{{system}}"), "percentunit",
         "Ceph: rgw_failed_req; SeaweedFS en RustFS: HTTP 4xx/5xx. TC3/TC6/TC7: geen fouten na client-retries – controleer ook de client-uitvoer.",
         thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 0.001}]), 8)
d.add(ts("Gemiddelde latency GET/PUT (server)", tgt(f'system:s3_latency_avg_seconds{{{S}, op=~"GET|PUT"}}', "{{system}} {{op}}"), "s",
         "Gemiddelde over 30 s: de enige maat die alle drie leveren (Ceph heeft geen histogram). Voor p99 zie de client-uitvoer.",
         dashed_regex=".* PUT$"), 8)
d.add(ts("S3-payload in/uit", tgt(f"system:s3_bytes:rate30s{{{S}}}", "{{system}} {{direction}}"), "Bps",
         "in = door clients geschreven, uit = door clients gelezen.", dashed_regex=".* out$"), 8)
d.add(ts("Loadgenerator-CPU", tgt('system:node_cpu_utilisation:avg{system="loadgen"}', "loadgen CPU"), "percentunit",
         "Boven 90% begrenst de loadgenerator de meting (§7.8, §7.10).", max_=1,
         thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 0.9}]), 8)

# ------------------------------------------------------------------ resources
d.row("Resourcegebruik en efficiëntie (H1, hoofdstuk 10)")
d.add(ts("CPU-cores in gebruik (som over storage-nodes)",
         [tgt(f"system:node_cpu_cores_used:sum{{{S}}}", "{{system}}"), tgt(f"system:node_cpu_cores:count{{{S}}}", "{{system}} beschikbaar")],
         "none", "Zonder idle, iowait en steal. Gestippeld = totaal aantal vCPU's.", dashed_regex=".* beschikbaar$", decimals=2), 8)
d.add(ts("CPU-cores per 1.000 req/s", tgt(f"system:cpu_cores_per_1k_rps{{{S}}}", "{{system}}"), "none",
         "Verhoudingsgetal voor het capacity planning model. Alleen boven 10 req/s.", decimals=2), 8)
d.add(ts("I/O wait (gemiddeld)", tgt(f"system:node_cpu_iowait:avg{{{S}}}", "{{system}}"), "percentunit"), 8)
d.add(ts("Geheugen gebruikt (som over nodes)",
         [tgt(f"system:node_memory_used_bytes:sum{{{S}}}", "{{system}}"), tgt(f"system:node_memory_total_bytes:sum{{{S}}}", "{{system}} totaal")],
         "bytes", "Ceph reserveert standaard 4 GiB per OSD (osd_memory_target).", dashed_regex=".* totaal$"), 8)
d.add(ts("Geheugen (GiB) per 1.000 req/s", tgt(f"system:memory_gib_per_1k_rps{{{S}}}", "{{system}}"), "none", decimals=2), 8)
d.add(ts("Write- en netwerk-amplificatie",
         [tgt(f"system:write_amplification_s3:ratio{{{S}}}", "{{system}} schijf"),
          tgt(f"system:network_amplification_s3:ratio{{{S}}}", "{{system}} netwerk")], "none",
         "Schijf-bytes resp. netwerk-TX van de nodes per byte S3-payload. Verwacht (schijf): Ceph EC 4+2 ≈ 1,5 / replica 3 ≈ 3; "
         "SeaweedFS 001 ≈ 2; RustFS volgens EC-pariteit. Alleen boven 1 MB/s payload.", dashed_regex=".* netwerk$", decimals=2), 8)

d.row("Schijf en netwerk")
d.add(ts("Schijf write-throughput", tgt(f"system:node_disk_written_bytes:rate30s{{{S}}}", "{{system}}"), "Bps"), 8)
d.add(ts("Schijf read-throughput", tgt(f"system:node_disk_read_bytes:rate30s{{{S}}}", "{{system}}"), "Bps"), 8)
d.add(ts("Drukste schijf (io-utilisatie)", tgt(f"system:node_disk_io_utilisation:max{{{S}}}", "{{system}}"), "percentunit",
         "Dicht bij 100% = schijf is de bottleneck (gp3: 3.000 IOPS / 125 MiB/s).", max_=1), 8)
d.add(ts("Schijf write-IOPS", tgt(f"system:node_disk_writes:rate30s{{{S}}}", "{{system}}"), "iops"), 8)
d.add(ts("Schijf read-IOPS", tgt(f"system:node_disk_reads:rate30s{{{S}}}", "{{system}}"), "iops"), 8)
d.add(ts("Netwerk TX/RX (storage-nodes + loadgen)",
         [tgt("system:node_network_transmit_bytes:rate30s", "{{system}} tx"), tgt("system:node_network_receive_bytes:rate30s", "{{system}} rx")],
         "Bps", dashed_regex=".* rx$"), 8)

# ------------------------------------------------------------------ opslag
d.row("Opslagefficiëntie (TC4)")
d.add(stat("Opslagverhouding ruw / logisch", tgt(f"last_over_time(system:storage_efficiency:ratio{{{S}}}[$__range])", "{{system}}"),
           "none", "Ceph: ruw gebruikt / som 'stored' van alle pools. SeaweedFS: fysieke / logische bucketgrootte. "
           "RustFS: ruw gebruik schijven / totale objectgrootte. Pas betrouwbaar met een gevulde dataset (> 100 MB).",
           decimals=2, color_mode="value"), 6, 5)
d.add(stat("Ruw gebruikt", tgt(f"last_over_time(system:storage_raw_used_bytes{{{S}}}[$__range])", "{{system}}"), "bytes", color_mode="value"), 6, 5)
d.add(stat("Logisch opgeslagen", tgt(f"last_over_time(system:storage_logical_bytes{{{S}}}[$__range])", "{{system}}"), "bytes", color_mode="value"), 6, 5)
d.add(text("Verwachting (tabel 7.3)", """
| | schema | factor |
|---|---|---|
| Ceph | EC 4+2 (≥ 6 hosts) | **1,5** |
| Ceph, 4 hosts | replica 3 | 3,0 |
| SeaweedFS | replicatie 001 | **2,0** |
| SeaweedFS, volle volumes | EC 10+4 | 1,4 |
| RustFS | EC, pariteit per set | EC:4 op 8 = **2,0** |
"""), 6, 5)
d.add(ts("Opslagverhouding in de tijd", tgt(f"system:storage_efficiency:ratio{{{S}}}", "{{system}}"), "none", decimals=2), 12, 7)
d.add(ts("Ruw vs. logisch", [tgt(f"system:storage_raw_used_bytes{{{S}}}", "{{system}} ruw"),
                             tgt(f"system:storage_logical_bytes{{{S}}}", "{{system}} logisch")], "bytes", dashed_regex=".* logisch$"), 12, 7)

# ------------------------------------------------------------------ stabiliteit
d.row("Beschikbaarheid en herstel (TC3, TC7, H6)")
d.add(ts("Componenten bereikbaar (scrape-targets UP)", tgt(f"system:targets_up:ratio{{{S}}}", "{{system}}"), "percentunit",
         "Zakt bij uitval van een node of daemon (T6).", max_=1), 8)
d.add(ts("Ceph: objecten degraded / misplaced / unfound",
         [tgt('max(ceph_num_objects_degraded{system="ceph"})', "degraded"),
          tgt('max(ceph_num_objects_misplaced{system="ceph"})', "misplaced"),
          tgt('max(ceph_num_objects_unfound{system="ceph"})', "unfound")], "none",
         "H6: Ceph herstelt automatisch; moet na uitval vanzelf naar 0. 'unfound' > 0 = mogelijk dataverlies."), 8)
d.add(ts("SeaweedFS: under-replicated volumes en placement-fouten",
         [tgt('sum(max by (collection, disk, rp, ttl) (SeaweedFS_master_under_replicated_volumes{system="seaweedfs"}))', "under-replicated"),
          tgt('count(max by (collection, id) (SeaweedFS_master_replica_placement_mismatch{system="seaweedfs"}) > 0)', "placement mismatch")],
         "none", "H6: bij SeaweedFS is herstel handmatig (volume.fix.replication / ec.rebuild)."), 8)
d.add(ts("RustFS: schijven offline en healing",
         [tgt('max(rustfs_cluster_health_drives_offline_count{system="rustfs"})', "offline"),
          tgt('max(sum by (instance) (rustfs_cluster_erasure_set_healing_drives_count{system="rustfs"}))', "healing")],
         "none", "RustFS heelt automatisch (scanner/heal). Tijd tot 0 = hersteltijd."), 8)
d.add(ts("Herstelactiviteit",
         [tgt('sum(max by (pool_id) (ceph_pool_recovering_bytes_per_sec{system="ceph"}))', "ceph recovery bytes/s"),
          tgt('sum(rate(SeaweedFS_volumeServer_ec_rebuild_total{system="seaweedfs"}[$__rate_interval]))', "seaweedfs EC-rebuilds/s"),
          tgt('max(sum by (instance) (rustfs_cluster_erasure_set_healing_drives_count{system="rustfs"}))', "rustfs schijven in healing")],
         "short", "Andere eenheden per systeem; kijk naar het verloop, niet naar de hoogte."), 8)
d.add(stat("Fouten in de geselecteerde periode", tgt(f"sum by (system) (sum_over_time(system:s3_errors:rate30s{{{S}}}[$__range:30s])) * 30", "{{system}}"),
           "none", "Benadering uit de 30s-rates. Voor TC3/TC7 is de client-uitvoer leidend.", decimals=0, color_mode="value"), 8, 8)
d.add(stat("Ceph-gezondheid", tgt('max(ceph_health_status{system="ceph"})'), "none", mappings=HEALTH_MAP,
           thresholds=color_steps("green", 1, "orange", 2, "red")["steps"]), 8, 4)
d.add(stat("SeaweedFS: master-leader", tgt('sum(SeaweedFS_master_is_leader{system="seaweedfs"})'), "none",
           "Precies 1 = gezond. 0 = geen Raft-quorum.", thresholds=color_steps("red", 1, "green", 2, "red")["steps"]), 8, 4)
d.add(stat("RustFS: schrijfquorum", tgt('min(rustfs_cluster_erasure_set_write_health{system="rustfs"})'), "none",
           "1 = alle erasure sets kunnen schrijven (TC7).",
           mappings=[{"type": "value", "options": {"1": {"text": "OK", "color": "green", "index": 0},
                                                   "0": {"text": "GEEN QUORUM", "color": "red", "index": 1}}}],
           thresholds=color_steps("red", 1, "green")["steps"]), 8, 4)

# ------------------------------------------------------------------ logs
d.row("Logs (fouten en waarschuwingen)")
d.add(logs("Storage-logs: error / warn / slow", f'{{system=~"{SYSTEMS}"}} |~ "(?i)(error|warn|fail|slow|timeout|degraded)"'), 24, 10)

d.write(sys.argv[1])
