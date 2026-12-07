#!/usr/bin/env python3
"""RustFS (sue-poc-storage09-12): gezondheid en prestaties uit Prometheus, met oordeel per meetpunt.

Bronnen: RustFS pusht OTLP naar de otel-collector (job 'rustfs', instance = hostnaam) en node_exporter (job 'node').
RustFS exporteert maar elke 30 s: daarom een rate-venster van 90 s (3 samples) in plaats van 1 min.
De latency-histogrammen per bewerking (rustfs_s3_get_object_duration_ms enz.) verschijnen pas na de eerste
request van dat type.

  ./checks/rustfs_check.py --van 14:00 --tot 15:45
"""
import sys
from promcheck import (FAIL, WARN, Check, at_least, at_most, at_most_warn, between, node_checks, run, s3_checks)

R = 'system="rustfs"'
RPS = f"sum(rate(rustfs_s3_http_requests_total{{{R}}}[$W]))"
S3_IN = f"sum(rate(rustfs_s3_put_object_size_bytes_sum{{{R}}}[$W]))"


def avg_lat(m):
    return f"sum(rate({m}_sum{{{R}}}[$W])) / 1000 / (sum(rate({m}_count{{{R}}}[$W])) > 0)"


def p99(m):
    return f"histogram_quantile(0.99, sum by (le) (rate({m}_bucket{{{R}}}[$W]))) / 1000"


def checks(nodes):
    H = "Gezondheid"
    return [
        Check(H, "Otel-collector bereikbaar", 'max(up{job="rustfs"})', judge=at_least(1), nodata=FAIL,
              note="alle RustFS-metrics lopen via de collector"),
        Check(H, "Nodes die metrics sturen",
              f"count(count by (instance) (rustfs_system_process_resident_memory_bytes{{{R}}}))",
              judge=at_least(nodes, nodes - 1), nodata=FAIL, note=f"verwacht {nodes}"),
        Check(H, "Schijven online", f"max(rustfs_cluster_health_drives_online_count{{{R}}}) / max(rustfs_cluster_health_drives_count{{{R}}})",
              "pct", judge=at_least(1, 0.5), nodata=FAIL),
        Check(H, "Schijven offline", f"max(rustfs_cluster_health_drives_offline_count{{{R}}})", judge=at_most_warn(0),
              note="bij uitval van een node gaan al zijn schijven offline"),
        Check(H, "Schrijfquorum (alle erasure sets)", f"min(rustfs_cluster_erasure_set_write_health{{{R}}})", judge=at_least(1),
              nodata=FAIL, note="0 = er zijn sets waarin niet geschreven kan worden"),
        Check(H, "Leesquorum (alle erasure sets)", f"min(rustfs_cluster_erasure_set_read_health{{{R}}})", judge=at_least(1),
              nodata=FAIL),
        Check(H, "Schijven in healing", f"max(sum by (instance) (rustfs_cluster_erasure_set_healing_drives_count{{{R}}}))",
              judge=at_most_warn(0), note="RustFS heelt automatisch; tijd tot 0 = hersteltijd"),

        Check("Fouten en herstel in het tijdvak (TC7, H6)", "Netwerkfouten naar schijven op andere nodes",
              f"sum(increase(rustfs_drive_op_network_error_total{{{R}}}[$RANGE])) or vector(0)", kind="window",
              judge=at_most_warn(0)),
        Check("Fouten en herstel in het tijdvak (TC7, H6)", "Schijven offline (max in tijdvak)",
              f"max(rustfs_cluster_health_drives_offline_count{{{R}}})", agg="max"),
        Check("Fouten en herstel in het tijdvak (TC7, H6)", "Schrijfquorum (slechtste moment)",
              f"min(rustfs_cluster_erasure_set_write_health{{{R}}})", agg="min", judge=at_least(1),
              note="TC7: moet 1 blijven bij uitval van één node"),

        Check("Capaciteit (TC4)", "Ruwe capaciteit gebruikt",
              f"max(rustfs_cluster_capacity_used_bytes{{{R}}}) / max(rustfs_cluster_capacity_raw_total_bytes{{{R}}})", "pct",
              judge=at_most(0.75, 0.85), nodata=FAIL),
        Check("Capaciteit (TC4)", "Logisch opgeslagen", f"max(rustfs_cluster_usage_objects_total_bytes{{{R}}})", "bytes",
              note="bijgewerkt door de scanner, met vertraging"),
        Check("Capaciteit (TC4)", "Opslagverhouding ruw / logisch",
              f"max(rustfs_cluster_capacity_used_bytes{{{R}}}) / (max(rustfs_cluster_usage_objects_total_bytes{{{R}}}) > 1e8)", "x",
              judge=between(1.5, 2.6), note="verwacht ≈ (data + pariteit) / data, EC:4 op 8 schijven ≈ 2; pas zinvol boven 100 MB"),
    ] + s3_checks(
        rps=RPS,
        errors=f'sum(rate(rustfs_s3_http_requests_total{{{R}, outcome=~"4xx|5xx|service_error"}}[$W]))',
        lat_avg={"GET": avg_lat("rustfs_s3_get_object_duration_ms"), "PUT": avg_lat("rustfs_s3_put_object_duration_ms"),
                 "LIST": avg_lat("rustfs_s3_list_objects_gather_duration_ms")},
        lat_p99={"GET": p99("rustfs_s3_get_object_duration_ms"), "PUT": p99("rustfs_s3_put_object_duration_ms")},
        s3_in=S3_IN,
        s3_out=f"sum(rate(rustfs_s3_get_object_size_bytes_sum{{{R}}}[$W]))",
        extra=[
            Check("S3-prestaties onder belasting", "Requests in behandeling, drukste node (max)",
                  f"max(sum by (instance) (rustfs_http_server_active_requests{{{R}}}))", "n", "max", loaded=True,
                  note="incl. intern verkeer tussen de nodes"),
        ],
    ) + node_checks("rustfs", nodes, "$W", s3_in_expr=S3_IN, rps_expr=RPS,
                    wa_range=(1.6, 3.0, "volgens EC-pariteit, EC:4 op 8 schijven ≈ 2"))


if __name__ == "__main__":
    sys.exit(run("rustfs", "RustFS – controle (storage09-12)", RPS, checks, rate_window="90s"))
