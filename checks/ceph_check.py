#!/usr/bin/env python3
"""Ceph (sue-poc-storage01-04): gezondheid en prestaties uit Prometheus, met oordeel per meetpunt.

Bronnen: mgr/prometheus-module (job 'ceph'), ceph-exporter (job 'ceph-exporter', RGW en OSD perf counters)
en node_exporter (job 'node'). Ceph RGW heeft geen latency-histogram: alleen gemiddelden aan serverkant,
percentielen komen uit warp.

  ./checks/ceph_check.py --van 14:00 --tot 15:45
"""
import sys
from promcheck import (FAIL, WARN, Check, at_least, at_most, at_most_warn, between, node_checks, run, s3_checks)

C = 'system="ceph"'
RPS = f"sum(rate(ceph_rgw_req{{{C}}}[$W]))"
S3_IN = f"sum(rate(ceph_rgw_op_put_obj_bytes{{{C}}}[$W]))"


def avg_lat(op):
    m = f"ceph_rgw_op_{op}_obj_lat"
    return f"sum(rate({m}_sum{{{C}}}[$W])) / (sum(rate({m}_count{{{C}}}[$W])) > 0)"


def checks(nodes):
    H = "Gezondheid"
    return [
        Check(H, "Ceph-gezondheid", f"max(ceph_health_status{{{C}}})", judge=at_most(0, 1), nodata=FAIL,
              note="0 = HEALTH_OK, 1 = HEALTH_WARN, 2 = HEALTH_ERR"),
        Check(H, "Actieve health-meldingen", f"ceph_health_detail{{{C}}} == 1", kind="list", label="name",
              judge=lambda n: WARN, note="zie 'ceph health detail'"),
        Check(H, "Monitors in quorum", f"sum(ceph_mon_quorum_status{{{C}}}) / count(ceph_mon_quorum_status{{{C}}})", "pct",
              judge=at_least(1, 0.51), nodata=FAIL, note="onder 50% = geen quorum, cluster staat stil"),
        Check(H, "Actieve mgr", f"sum(ceph_mgr_status{{{C}}})", judge=at_least(1), nodata=FAIL),
        Check(H, "OSD's up", f"sum(ceph_osd_up{{{C}}}) / count(ceph_osd_up{{{C}}})", "pct", judge=at_least(1, 0.75), nodata=FAIL),
        Check(H, "OSD's in", f"sum(ceph_osd_in{{{C}}}) / count(ceph_osd_in{{{C}}})", "pct", judge=at_least(1, 0.75), nodata=FAIL),
        Check(H, "OSD's die down zijn", f"ceph_osd_up{{{C}}} == 0", kind="list", label="ceph_daemon", judge=lambda n: WARN),
        Check(H, "PG's active+clean", f"sum(ceph_pg_clean{{{C}}}) / sum(ceph_pg_total{{{C}}})", "pct",
              judge=at_least(1, 0), nodata=FAIL, note="onder 100% = recovery/backfill bezig"),
        Check(H, "PG's down / incomplete / stale",
              f"sum(ceph_pg_down{{{C}}}) + sum(ceph_pg_incomplete{{{C}}}) + sum(ceph_pg_stale{{{C}}})",
              judge=at_most(0), note="> 0 = data (tijdelijk) onbereikbaar"),
        Check(H, "Objecten degraded", f"max(ceph_num_objects_degraded{{{C}}})", judge=at_most_warn(0)),
        Check(H, "Objecten misplaced", f"max(ceph_num_objects_misplaced{{{C}}})", judge=at_most_warn(0)),
        Check(H, "Objecten unfound", f"max(ceph_num_objects_unfound{{{C}}})", judge=at_most(0), note="> 0 = mogelijk dataverlies"),
        Check(H, "Slow ops", f"max(ceph_healthcheck_slow_ops{{{C}}})", judge=at_most_warn(0)),
        Check(H, "Ceph-targets niet bereikbaar", f'up{{{C}, job=~"ceph|ceph-exporter"}} == 0', kind="list", label="job,instance"),

        Check("Herstel in het tijdvak (TC7, H6)", "Objecten degraded (max in tijdvak)", f"max(ceph_num_objects_degraded{{{C}}})",
              agg="max", note="Ceph herstelt automatisch; moet aan het eind weer 0 zijn"),
        Check("Herstel in het tijdvak (TC7, H6)", "OSD's down (max in tijdvak)", f"count(ceph_osd_up{{{C}}} == 0) or vector(0)",
              agg="max"),

        Check("Capaciteit (TC4)", "Ruwe capaciteit gebruikt",
              f"max(ceph_cluster_total_used_raw_bytes{{{C}}}) / max(ceph_cluster_total_bytes{{{C}}})", "pct",
              judge=at_most(0.75, 0.85), nodata=FAIL, note="Ceph blokkeert schrijven bij 95% (full_ratio)"),
        Check("Capaciteit (TC4)", "Logisch opgeslagen", f"sum(max by (pool_id) (ceph_pool_stored{{{C}}}))", "bytes"),
        Check("Capaciteit (TC4)", "Opslagverhouding ruw / logisch",
              f"max(ceph_cluster_total_used_raw_bytes{{{C}}}) / (sum(max by (pool_id) (ceph_pool_stored{{{C}}})) > 1e8)", "x",
              judge=between(1.3, 3.3), note="verwacht ≈ 1,5 bij EC 4+2, ≈ 3 bij replica 3; pas zinvol boven 100 MB"),
    ] + s3_checks(
        rps=RPS,
        errors=f"sum(rate(ceph_rgw_failed_req{{{C}}}[$W]))",
        lat_avg={"GET": avg_lat("get"), "PUT": avg_lat("put"), "LIST": avg_lat("list")},
        lat_p99=None,  # RGW heeft geen histogram
        s3_in=S3_IN,
        s3_out=f"sum(rate(ceph_rgw_op_get_obj_bytes{{{C}}}[$W]))",
        extra=[
            Check("S3-prestaties onder belasting", "OSD-leeslatency gemiddeld",
                  f"sum(rate(ceph_osd_op_r_latency_sum{{{C}}}[$W])) / (sum(rate(ceph_osd_op_r_latency_count{{{C}}}[$W])) > 0)",
                  "s", "mean", loaded=True),
            Check("S3-prestaties onder belasting", "OSD-schrijflatency gemiddeld",
                  f"sum(rate(ceph_osd_op_w_latency_sum{{{C}}}[$W])) / (sum(rate(ceph_osd_op_w_latency_count{{{C}}}[$W])) > 0)",
                  "s", "mean", loaded=True),
            Check("S3-prestaties onder belasting", "OSD commit-latency traagste OSD (max)",
                  f"max(ceph_osd_commit_latency_ms{{{C}}}) / 1000", "s", "max", at_most_warn(0.1), loaded=True,
                  note="> 100 ms: trage schijf of overbelaste OSD"),
        ],
    ) + node_checks("ceph", nodes, "$W", s3_in_expr=S3_IN, rps_expr=RPS,
                    wa_range=(1.3, 3.5, "≈ 1,5 bij EC 4+2, ≈ 3 bij replica 3 (plus WAL/metadata)"))


if __name__ == "__main__":
    sys.exit(run("ceph", "Ceph – controle (storage01-04)", RPS, checks, rate_window="1m"))
