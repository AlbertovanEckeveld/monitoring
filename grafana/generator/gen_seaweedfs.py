"""SeaweedFS – kerncijfers PoC (master, volume, filer, s3)."""
import sys
from lib import *

W = 'system="seaweedfs"'
RI = "$__rate_interval"
d = Dash("poc-seaweedfs", "SeaweedFS – kerncijfers PoC", ["storage-benchmark", "seaweedfs"],
         "De meetpunten uit hoofdstuk 7 voor SeaweedFS. Details: het officiële SeaweedFS-dashboard in deze map.",
         links=LINKS, annotations=runs_annotation("seaweedfs"))


def comp(c):
    return f'{W}, component="{c}"'


d.row("Clusterstatus")
d.add(stat("Master-leader", tgt(f"sum(SeaweedFS_master_is_leader{{{W}}})"), "none", "Precies 1 = gezond. 0 = geen Raft-quorum.",
           thresholds=color_steps("red", 1, "green", 2, "red")["steps"]), 4, 4)
for c, title in [("master", "Masters bereikbaar"), ("volume", "Volumeservers bereikbaar"), ("filer", "Filers bereikbaar"), ("s3", "S3-gateways bereikbaar")]:
    d.add(stat(title, [tgt(f"sum(up{{{comp(c)}}})", "up"), tgt(f"count(up{{{comp(c)}}})", "totaal")], "none",
               text_mode="value_and_name", color_mode="none", orientation="horizontal"), 4, 4)
d.add(stat("Opslagverhouding fysiek / logisch", tgt(f"system:storage_efficiency:ratio{{{W}}}"), "none",
           "TC4. Verwacht 2,0 bij replicatie 001; 1,4 voor volumes die met ec.encode zijn omgezet (10+4).", decimals=2, color_mode="none"), 4, 4)
d.add(stat("Under-replicated volumes", tgt(f"sum(max by (collection, disk, rp, ttl) (SeaweedFS_master_under_replicated_volumes{{{W}}}))"),
           "none", thresholds=color_steps("green", 1, "red")["steps"]), 4, 4)
d.add(stat("Volumes met placement-fout", tgt(f"count(max by (collection, id) (SeaweedFS_master_replica_placement_mismatch{{{W}}}) > 0) or vector(0)"),
           "none", thresholds=color_steps("green", 1, "red")["steps"]), 4, 4)
d.add(stat("Read-only volumes", tgt(f"sum(SeaweedFS_volumeServer_read_only_volumes{{{W}}})"), "none",
           "Volle of beschadigde volumes; kandidaten voor ec.encode.", thresholds=color_steps("green", 1, "orange")["steps"]), 4, 4)
d.add(stat("Volumes / maximum", [tgt(f"sum(SeaweedFS_volumeServer_volumes{{{W}}})", "volumes"),
                                 tgt(f"sum(SeaweedFS_volumeServer_max_volumes{{{W}}})", "max")], "none",
           text_mode="value_and_name", color_mode="none", orientation="horizontal"), 4, 4)
d.add(stat("Objecten (S3)", tgt(f"system:s3_objects:sum{{{W}}}"), "short", color_mode="none"), 4, 4)
d.add(stat("Versie", tgt(f"count by (version) (SeaweedFS_build_info{{{W}}})", "{{version}}"), "none", color_mode="none", text_mode="name"), 4, 4)

d.row("S3-gateway")
# Geen component-filter: S3 draait in de filer en de relabel naar component=s3 is later toegevoegd,
# dus oudere data heeft component=filer. De metricnaam (SeaweedFS_s3_*) is al eenduidig.
s3 = W
d.add(ts("S3-requests/s per bewerking", [tgt(f"sum by (type) (rate(SeaweedFS_s3_request_total{{{s3}}}[{RI}]))", "{{type}}"),
                                         tgt(f"sum(rate(SeaweedFS_s3_request_total{{{s3}}}[{RI}]))", "totaal")], "reqps",
         "HEAD valt onder GET. TC6: 1.365 req/s.", dashed_regex="^totaal$"), 8)
d.add(ts("S3-requests/s per HTTP-status", tgt(f"sum by (code) (rate(SeaweedFS_s3_request_total{{{s3}}}[{RI}]))", "{{code}}"), "reqps",
         "4xx/5xx tellen in de vergelijking als fout."), 8)
d.add(ts("S3-latency p50 / p99 per bewerking", [
    tgt(f"histogram_quantile(0.5, sum by (le, type) (rate(SeaweedFS_s3_request_seconds_bucket{{{s3}}}[{RI}])))", "{{type}} p50"),
    tgt(f"histogram_quantile(0.99, sum by (le, type) (rate(SeaweedFS_s3_request_seconds_bucket{{{s3}}}[{RI}])))", "{{type}} p99")],
    "s", "In de vergelijking wordt het gemiddelde gebruikt (Ceph heeft geen histogram).", dashed_regex=".* p99$"), 8)
d.add(ts("S3-latency gemiddeld per bewerking",
         tgt(f"sum by (type) (rate(SeaweedFS_s3_request_seconds_sum{{{s3}}}[{RI}])) / (sum by (type) (rate(SeaweedFS_s3_request_seconds_count{{{s3}}}[{RI}])) > 0)", "{{type}}"),
         "s", "Zelfde maat als in het vergelijkingsdashboard."), 8)
d.add(ts("Time to first byte p99", tgt(f"histogram_quantile(0.99, sum by (le, type) (rate(SeaweedFS_s3_time_to_first_byte_millisecond_bucket{{{s3}}}[{RI}])))", "{{type}}"), "ms"), 8)
d.add(ts("S3-payload in/uit", [tgt(f"sum(rate(SeaweedFS_s3_bucket_traffic_received_bytes_total{{{s3}}}[{RI}]))", "in"),
                               tgt(f"sum(rate(SeaweedFS_s3_bucket_traffic_sent_bytes_total{{{s3}}}[{RI}]))", "uit")], "Bps"), 8)
d.add(ts("Requests in behandeling", tgt(f"sum by (type) (SeaweedFS_s3_in_flight_requests{{{s3}}})", "{{type}}"), "none",
         "Groeit dit door, dan is de gateway verzadigd."), 8)
d.add(ts("Uploads in behandeling", [tgt(f"sum(SeaweedFS_s3_in_flight_upload_count{{{s3}}})", "uploads"),
                                     tgt(f"sum(SeaweedFS_s3_in_flight_upload_bytes{{{s3}}})", "bytes")], "short",
         "Lopende PUT-uploads (aantal en bytes). SeaweedFS 4.40 heeft geen PUT-fasenmetric.", dashed_regex="^bytes$"), 8)
d.add(ts("Lifecycle / verwijderde objecten (TC5)", [
    tgt(f"sum by (bucket) (increase(SeaweedFS_s3_deleted_objects{{{s3}}}[5m]))", "verwijderd {{bucket}} (5 min)"),
    tgt(f"sum by (kind, outcome) (rate(SeaweedFS_s3_lifecycle_dispatch_total{{{s3}}}[5m])) * 60", "lifecycle {{kind}} {{outcome}} /min")],
    "none", "H3: geen transities, alleen expiratie. De lifecycle-teller verschijnt pas zodra de lifecycle iets uitvoert."), 8)

d.row("Filer (metadata, H4)")
fl = comp("filer")
# S3 draait ín de filer en praat direct met de filer-store: SeaweedFS_filer_request_* (HTTP-API van de
# filer) blijft dan leeg. De filer-store-metrics (postgres2) laten de metadata-belasting wel zien.
d.add(ts("Filer-store requests/s", tgt(f"sum by (store, type) (rate(SeaweedFS_filerStore_request_total{{{fl}}}[{RI}]))", "{{store}} {{type}}"),
         "reqps", "Metadata-operaties op de filer-store (postgres2)."), 8)
d.add(ts("Filer-store latency gemiddeld", tgt(f"sum by (store, type) (rate(SeaweedFS_filerStore_request_seconds_sum{{{fl}}}[{RI}])) / (sum by (store, type) (rate(SeaweedFS_filerStore_request_seconds_count{{{fl}}}[{RI}])) > 0)", "{{store}} {{type}}"),
         "s"), 8)
d.add(ts("Filer-store latency p99", tgt(f"histogram_quantile(0.99, sum by (le, store, type) (rate(SeaweedFS_filerStore_request_seconds_bucket{{{fl}}}[{RI}])))", "{{store}} {{type}}"),
         "s", "H4: LIST direct na schrijven hangt van de filer-opslag af."), 8)

d.row("Volumeservers")
vs = comp("volume")
d.add(ts("Volume-requests/s per server", tgt(f"sum by (instance, type) (rate(SeaweedFS_volumeServer_request_total{{{vs}}}[{RI}]))", "{{instance}} {{type}}"), "reqps"), 8)
d.add(ts("Volume-latency p99", tgt(f"histogram_quantile(0.99, sum by (le, type) (rate(SeaweedFS_volumeServer_request_seconds_bucket{{{vs}}}[{RI}])))", "{{type}}"), "s"), 8)
d.add(ts("Opslag per volumeserver", tgt(f'sum by (instance) (SeaweedFS_volumeServer_total_disk_size{{{vs}, type="normal"}})', "{{instance}}"), "bytes"), 8)
d.add(ts("Volumes per server", [tgt(f'sum by (instance) (SeaweedFS_volumeServer_volumes{{{vs}, type="volume"}})', "{{instance}} volumes"),
                                tgt(f'sum by (instance) (SeaweedFS_volumeServer_volumes{{{vs}, type=~"ec.*"}})', "{{instance}} EC-shards"),
                                tgt(f"sum by (instance) (SeaweedFS_volumeServer_max_volumes{{{vs}}})", "{{instance}} max")], "none",
         dashed_regex=".* max$"), 8)
d.add(ts("I/O-fouten", [tgt(f"sum(rate(SeaweedFS_volumeServer_file_write_failures{{{vs}}}[{RI}]))", "write failures"),
                        tgt(f"sum(rate(SeaweedFS_volumeServer_file_read_failures{{{vs}}}[{RI}]))", "read failures"),
                        tgt(f"sum(rate(SeaweedFS_volumeServer_storage_io_error_total{{{vs}}}[{RI}]))", "storage I/O errors")], "ops",
         thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 0.01}]), 8)
d.add(ts("Replicatie tussen volumeservers", [
    tgt(f"sum by (operation, result) (rate(SeaweedFS_volumeServer_replication_operations_total{{{vs}}}[{RI}]))", "{{operation}} {{result}}"),
    tgt(f"sum by (operation, reason) (rate(SeaweedFS_volumeServer_replication_failures_total{{{vs}}}[{RI}]))", "MISLUKT {{operation}} {{reason}}")],
    "ops", "Replicatie 001: elke write gaat naar een tweede server."), 8)

d.row("Herstel en dataveiligheid (TC7, H6)")
d.add(ts("Under-replicated volumes", tgt(f"sum(max by (collection, disk, rp, ttl) (SeaweedFS_master_under_replicated_volumes{{{W}}}))", "under-replicated"),
         "none", "SeaweedFS herstelt dit niet vanzelf: 'volume.fix.replication' in weed shell (H6)."), 8)
d.add(ts("EC-rebuilds", tgt(f"sum by (result) (rate(SeaweedFS_volumeServer_ec_rebuild_total{{{W}}}[5m])) * 60", "{{result}}"), "none",
         "Per minuut. Handmatig gestart met 'ec.rebuild' (H6)."), 8)
d.add(ts("Leaderwissels en verbroken verbindingen", [
    tgt(f"sum(increase(SeaweedFS_master_leader_changes{{{W}}}[5m]))", "leaderwissels (5 min)"),
    tgt(f"sum(increase(SeaweedFS_volumeServer_master_disconnections{{{W}}}[5m]))", "volume→master disconnects (5 min)")], "none"), 8)

d.row("Resources per component (H1)")
d.add(ts("CPU per component", tgt(f"sum by (component, instance) (rate(process_cpu_seconds_total{{{W}}}[{RI}]))", "{{component}} @ {{instance}}"),
         "none", "Cores per weed-proces.", decimals=2), 8)
d.add(ts("Geheugen (RSS) per component", tgt(f"sum by (component, instance) (process_resident_memory_bytes{{{W}}})", "{{component}} @ {{instance}}"), "bytes"), 8)
d.add(ts("Goroutines per component", tgt(f"sum by (component, instance) (go_goroutines{{{W}}})", "{{component}} @ {{instance}}"), "none"), 8)

d.row("Hosts (node_exporter)")
host_panels(d, "seaweedfs")

d.row("Logs")
d.add(logs("SeaweedFS-logs: error / warn / slow", '{system="seaweedfs"} |~ "(?i)(error|warn|fail|slow|timeout)"'), 24, 10)

d.write(sys.argv[1])
