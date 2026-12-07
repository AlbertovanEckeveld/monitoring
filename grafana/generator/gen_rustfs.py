"""RustFS – kerncijfers PoC (gedistribueerd, erasure coding). Metrics via OTLP -> otel-collector -> job 'rustfs'.

Metric-namen gecontroleerd in de broncode van RustFS 1.0.7. 'instance' = host_name uit OTEL_RESOURCE_ATTRIBUTES.
"""
import sys
from lib import *

R = 'system="rustfs"'
RI = "$__rate_interval"
d = Dash("poc-rustfs", "RustFS – kerncijfers PoC", ["storage-benchmark", "rustfs"],
         "De meetpunten uit hoofdstuk 7 voor RustFS. Details: het officiële RustFS-dashboard in deze map.",
         links=LINKS, annotations=runs_annotation("rustfs"))

HTTP = f"rustfs_s3_http_requests_total{{{R}}}"

d.row("Clusterstatus")
d.add(stat("Nodes die metrics sturen", [tgt(f"count(count by (instance) (rustfs_http_server_requests_total{{{R}}}) or count by (instance) (rustfs_system_process_resident_memory_bytes{{{R}}}))", "nodes")],
           "none", "Aantal RustFS-nodes waarvan de laatste 5 min metrics binnenkwamen (via de otel-collector).", color_mode="none"), 4, 4)
d.add(stat("Schijven online / totaal", [tgt(f"max(rustfs_cluster_health_drives_online_count{{{R}}})", "online"),
                                        tgt(f"max(rustfs_cluster_health_drives_count{{{R}}})", "totaal")], "none",
           text_mode="value_and_name", color_mode="none", orientation="horizontal"), 4, 4)
d.add(stat("Schijven offline", tgt(f"max(rustfs_cluster_health_drives_offline_count{{{R}}})"), "none",
           thresholds=color_steps("green", 1, "red")["steps"]), 4, 4)
d.add(stat("Schrijfquorum (alle sets)", tgt(f"min(rustfs_cluster_erasure_set_write_health{{{R}}})"), "none",
           "1 = alle erasure sets kunnen schrijven (TC7).",
           mappings=[{"type": "value", "options": {"1": {"text": "OK", "color": "green", "index": 0},
                                                   "0": {"text": "GEEN QUORUM", "color": "red", "index": 1}}}],
           thresholds=color_steps("red", 1, "green")["steps"]), 4, 4)
d.add(stat("EC-schema (data + pariteit)", [tgt(f"max(rustfs_cluster_erasure_set_data_shards{{{R}}})", "data"),
                                           tgt(f"max(rustfs_cluster_erasure_set_parity{{{R}}})", "pariteit")], "none",
           "Leg dit vast in tabel 7.3. Opslagfactor = (data + pariteit) / data.", text_mode="value_and_name", color_mode="none",
           orientation="horizontal"), 4, 4)
d.add(stat("Opslagverhouding ruw / logisch", tgt(f"system:storage_efficiency:ratio{{{R}}}"), "none",
           "TC4. Gemeten ruw schijfgebruik / totale objectgrootte. Verwacht ≈ (data + pariteit) / data.", decimals=2, color_mode="none"), 4, 4)

d.add(stat("Capaciteit gebruikt", tgt(f"max(rustfs_cluster_capacity_used_bytes{{{R}}}) / max(rustfs_cluster_capacity_raw_total_bytes{{{R}}})"),
           "percentunit", thresholds=color_steps("green", 0.75, "orange", 0.85, "red")["steps"], graph=True), 6, 4)
d.add(stat("Bruikbare capaciteit", tgt(f"max(rustfs_cluster_capacity_usable_total_bytes{{{R}}})"), "bytes", color_mode="none"), 6, 4)
d.add(stat("Objecten", tgt(f"max(rustfs_cluster_usage_objects_count{{{R}}})"), "short",
           "Bijgewerkt door de scanner (met vertraging).", color_mode="none"), 6, 4)
d.add(stat("Logische data", tgt(f"max(rustfs_cluster_usage_objects_total_bytes{{{R}}})"), "bytes", color_mode="none"), 6, 4)

d.row("S3")
d.add(ts("S3-requests/s per HTTP-methode", [tgt(f"sum by (method) (rate({HTTP}[{RI}]))", "{{method}}"),
                                            tgt(f"sum(rate({HTTP}[{RI}]))", "totaal")], "reqps",
         "Alleen S3-requests (rustfs_s3_http_requests_total), niet het interne verkeer tussen de nodes. TC6: 1.365 req/s.",
         dashed_regex="^totaal$"), 8)
d.add(ts("S3-requests/s per operatie", tgt(f"topk(10, sum by (op) (rate({HTTP}[{RI}])) > 0)", "{{op}}"), "reqps"), 8)
d.add(ts("S3-requests/s per uitkomst", tgt(f"sum by (outcome) (rate({HTTP}[{RI}]))", "{{outcome}}"), "reqps",
         "4xx/5xx/service_error tellen in de vergelijking als fout."), 8)

for op, m in [("GET", "rustfs_s3_get_object_duration_ms"), ("PUT", "rustfs_s3_put_object_duration_ms")]:
    d.add(ts(f"{op}-latency p50 / p99 / gemiddeld", [
        tgt(f"histogram_quantile(0.5, sum by (le) (rate({m}_bucket{{{R}}}[{RI}]))) / 1000", "p50"),
        tgt(f"histogram_quantile(0.99, sum by (le) (rate({m}_bucket{{{R}}}[{RI}]))) / 1000", "p99"),
        tgt(f"sum(rate({m}_sum{{{R}}}[{RI}])) / 1000 / (sum(rate({m}_count{{{R}}}[{RI}])) > 0)", "gemiddeld")],
        "s", "In de vergelijking wordt het gemiddelde gebruikt (Ceph heeft geen histogram).", dashed_regex="^p99$"), 8)
d.add(ts("S3-payload in/uit", [tgt(f"sum(rate(rustfs_s3_put_object_size_bytes_sum{{{R}}}[{RI}]))", "in (PUT)"),
                               tgt(f"sum(rate(rustfs_s3_get_object_size_bytes_sum{{{R}}}[{RI}]))", "uit (GET)")], "Bps"), 8)
d.add(ts("GET-fasen p95", tgt(f'topk(8, histogram_quantile(0.95, sum by (le, stage) (rate(rustfs_io_get_object_stage_duration_seconds_bucket{{{R}, path="set_disk"}}[{RI}]))))', "{{stage}}"),
         "s", "Waar een GET zijn tijd kwijt is (metadata, quorum, stripe-read, decode). RustFS heeft geen PUT-fasenmetric."), 8)
d.add(ts("Requests in behandeling per node", tgt(f"sum by (instance) (rustfs_http_server_active_requests{{{R}}})", "{{instance}}"), "none",
         "Incl. intern verkeer. Groeit dit door, dan is de node verzadigd."), 8)
d.add(ts("LIST-latency gemiddeld", tgt(f"sum(rate(rustfs_s3_list_objects_gather_duration_ms_sum{{{R}}}[{RI}])) / 1000 / (sum(rate(rustfs_s3_list_objects_gather_duration_ms_count{{{R}}}[{RI}])) > 0)", "LIST"),
         "s", "H4: LIST direct na schrijven."), 8)

d.row("Herstel en dataveiligheid (TC7, H6)")
d.add(ts("Schijven online / offline", [tgt(f"max(rustfs_cluster_health_drives_online_count{{{R}}})", "online"),
                                       tgt(f"max(rustfs_cluster_health_drives_offline_count{{{R}}})", "offline")], "none",
         "Bij uitval van een node (T6) gaan al zijn schijven offline."), 8)
d.add(ts("Healing", tgt(f"max(sum by (instance) (rustfs_cluster_erasure_set_healing_drives_count{{{R}}}))", "schijven in healing"), "none",
         "RustFS heelt automatisch na terugkeer van een schijf/node. Tijd tot 0 = hersteltijd."), 8)
d.add(ts("Quorum per erasure set", [tgt(f"min(rustfs_cluster_erasure_set_write_health{{{R}}})", "schrijven"),
                                    tgt(f"min(rustfs_cluster_erasure_set_read_health{{{R}}})", "lezen")], "none",
         "1 = quorum gehaald. TC7: lezen en schrijven blijven mogelijk bij uitval van één node.", max_=1), 8)
d.add(ts("Netwerkfouten naar schijven op andere nodes", tgt(f"sum by (instance) (rate(rustfs_drive_op_network_error_total{{{R}}}[{RI}]))", "{{instance}}"), "ops",
         "Stijgt bij netwerkproblemen of een trage/uitgevallen node."), 8)

d.row("Resources per node (H1)")
d.add(ts("Geheugen (RSS) RustFS-proces", tgt(f"sum by (instance) (rustfs_system_process_resident_memory_bytes{{{R}}})", "{{instance}}"), "bytes"), 8)
d.add(ts("CPU RustFS-proces (zoals gerapporteerd)", tgt(f"sum by (instance) (rustfs_system_process_cpu_usage{{{R}}})", "{{instance}}"), "short",
         "Eenheid zoals RustFS hem rapporteert. Voor de vergelijking telt CPU op hostniveau (node_exporter)."), 8)
d.add(ts("Capaciteit per schijf", tgt(f"max by (server, drive) (rustfs_cluster_drive_used_bytes{{{R}}})", "{{server}} {{drive}}"), "bytes",
         "Gelijkmatig verdeeld = gezonde erasure sets."), 8)

d.row("Hosts (node_exporter)")
host_panels(d, "rustfs")

d.row("Logs")
d.add(logs("RustFS-logs: error / warn", '{system="rustfs"} |~ "(?i)(error|warn|fail|slow|timeout|offline|heal)"'), 24, 10)

d.write(sys.argv[1])
