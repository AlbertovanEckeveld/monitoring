#!/usr/bin/env python3
"""SeaweedFS (sue-poc-storage05-08): gezondheid en prestaties uit Prometheus, met oordeel per meetpunt.

Bronnen: master, volume en filer (met ingebouwde S3) via job 'seaweedfs', en node_exporter (job 'node').
Geen component-filter op de S3-metrics: S3 draait in de filer en oudere data heeft component=filer.
Fouttellers (write/read failures, I/O errors, replicatie) bestaan pas na de eerste fout: ontbreken = 0.

  ./checks/seaweedfs_check.py --van 14:00 --tot 15:45
"""
import sys
from promcheck import (FAIL, OK, WARN, Check, at_least, at_most, at_most_warn, between, node_checks, run, s3_checks)

S = 'system="seaweedfs"'
REQ = f"SeaweedFS_s3_request_total{{{S}}}"
RPS = f"sum(rate({REQ}[$W]))"
S3_IN = f"sum(rate(SeaweedFS_s3_bucket_traffic_received_bytes_total{{{S}}}[$W]))"


def avg_lat(t):
    m = "SeaweedFS_s3_request_seconds"
    return f'sum(rate({m}_sum{{{S}, type="{t}"}}[$W])) / (sum(rate({m}_count{{{S}, type="{t}"}}[$W])) > 0)'


def p99(t):
    return f'histogram_quantile(0.99, sum by (le) (rate(SeaweedFS_s3_request_seconds_bucket{{{S}, type="{t}"}}[$W])))'


def errors_in_window(metric):
    return f"sum(increase({metric}{{{S}}}[$RANGE])) or vector(0)"


def up_ratio(component):
    return f'sum(up{{{S}, component="{component}"}}) / count(up{{{S}, component="{component}"}})'


def checks(nodes):
    H, E = "Gezondheid", "Fouten in het tijdvak"
    return [
        Check(H, "Master-leader", f"sum(SeaweedFS_master_is_leader{{{S}}})", judge=lambda v: OK if v == 1 else FAIL, nodata=FAIL,
              note="precies 1 = gezond; 0 = geen Raft-quorum"),
        Check(H, "Masters bereikbaar", up_ratio("master"), "pct", judge=at_least(1, 0.6), nodata=FAIL,
              note="minder dan 2 van 3 = geen quorum"),
        Check(H, "Volumeservers bereikbaar", up_ratio("volume"), "pct", judge=at_least(1, 0.5), nodata=FAIL),
        Check(H, "Filers (met S3) bereikbaar", up_ratio("filer"), "pct", judge=at_least(1, 0.5), nodata=FAIL),
        Check(H, "SeaweedFS-targets niet bereikbaar", f"up{{{S}, job=\"seaweedfs\"}} == 0", kind="list", label="component,instance"),
        Check(H, "Under-replicated volumes",
              f"sum(max by (collection, disk, rp, ttl) (SeaweedFS_master_under_replicated_volumes{{{S}}}))",
              judge=at_most_warn(0), note="herstelt niet vanzelf: 'volume.fix.replication' in weed shell (H6)"),
        Check(H, "Volumes met placement-fout",
              f"count(max by (collection, id) (SeaweedFS_master_replica_placement_mismatch{{{S}}}) > 0) or vector(0)",
              judge=at_most_warn(0)),
        Check(H, "Read-only volumes", f"sum(SeaweedFS_volumeServer_read_only_volumes{{{S}}})", judge=at_most_warn(0),
              note="vol of beschadigd; kandidaat voor ec.encode"),

        Check(E, "Schrijffouten op volumeservers", errors_in_window("SeaweedFS_volumeServer_file_write_failures"),
              kind="window", judge=at_most(0)),
        Check(E, "Leesfouten op volumeservers", errors_in_window("SeaweedFS_volumeServer_file_read_failures"),
              kind="window", judge=at_most(0)),
        Check(E, "Opslag-I/O-fouten", errors_in_window("SeaweedFS_volumeServer_storage_io_error_total"), kind="window",
              judge=at_most(0)),
        Check(E, "Mislukte replicaties", errors_in_window("SeaweedFS_volumeServer_replication_failures_total"), kind="window",
              judge=at_most(0)),
        Check(E, "Leaderwissels", errors_in_window("SeaweedFS_master_leader_changes"), kind="window", judge=at_most_warn(0)),
        Check(E, "Volume→master verbindingen verbroken", errors_in_window("SeaweedFS_volumeServer_master_disconnections"),
              kind="window", judge=at_most_warn(0)),

        Check("Capaciteit (TC4)", "Volumes / maximum",
              f"sum(SeaweedFS_volumeServer_volumes{{{S}}}) / sum(SeaweedFS_volumeServer_max_volumes{{{S}}})", "pct",
              judge=at_most(0.8, 0.95), nodata=FAIL, note="bij 100% kunnen er geen nieuwe volumes bij"),
        Check("Capaciteit (TC4)", "Logisch opgeslagen (buckets)", f"sum(max by (bucket) (SeaweedFS_s3_bucket_size_bytes{{{S}}}))",
              "bytes"),
        Check("Capaciteit (TC4)", "Opslagverhouding fysiek / logisch",
              f"sum(max by (bucket) (SeaweedFS_s3_bucket_physical_size_bytes{{{S}}}))"
              f" / (sum(max by (bucket) (SeaweedFS_s3_bucket_size_bytes{{{S}}})) > 1e8)", "x",
              judge=between(1.3, 2.3), note="verwacht ≈ 2,0 bij replicatie 001, ≈ 1,4 na ec.encode; pas zinvol boven 100 MB."
                                            " Na deletes loopt 'fysiek' achter tot de vacuum heeft gedraaid"),
    ] + s3_checks(
        rps=RPS,
        errors=f'sum(rate(SeaweedFS_s3_request_total{{{S}, code=~"[45].."}}[$W]))',
        lat_avg={"GET": avg_lat("GET"), "PUT": avg_lat("PUT"), "LIST": avg_lat("LIST")},
        lat_p99={"GET": p99("GET"), "PUT": p99("PUT")},
        s3_in=S3_IN,
        s3_out=f"sum(rate(SeaweedFS_s3_bucket_traffic_sent_bytes_total{{{S}}}[$W]))",
        extra=[
            Check("S3-prestaties onder belasting", "Requests in behandeling (max)",
                  f"sum(SeaweedFS_s3_in_flight_requests{{{S}}})", "n", "max", loaded=True,
                  note="blijft dit groeien, dan is de gateway verzadigd"),
            Check("S3-prestaties onder belasting", "Filer-store latency gemiddeld (metadata, H4)",
                  f"sum(rate(SeaweedFS_filerStore_request_seconds_sum{{{S}}}[$W]))"
                  f" / (sum(rate(SeaweedFS_filerStore_request_seconds_count{{{S}}}[$W])) > 0)", "s", "mean", loaded=True),
            Check("S3-prestaties onder belasting", "Filer-store latency p99 (max)",
                  f"histogram_quantile(0.99, sum by (le) (rate(SeaweedFS_filerStore_request_seconds_bucket{{{S}}}[$W])))",
                  "s", "max", at_most_warn(0.1), loaded=True, note="> 100 ms: postgres wordt de bottleneck"),
        ],
    ) + node_checks("seaweedfs", nodes, "$W", s3_in_expr=S3_IN, rps_expr=RPS,
                    wa_range=(1.7, 3.0, "≈ 2 bij replicatie 001 (plus metadata)"))


if __name__ == "__main__":
    sys.exit(run("seaweedfs", "SeaweedFS – controle (storage05-08)", RPS, checks, rate_window="1m"))
