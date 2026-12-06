"""Ceph – kerncijfers PoC (cephadm, RGW)."""
import sys
from lib import *

C = 'system="ceph"'
RI = "$__rate_interval"
d = Dash("poc-ceph", "Ceph – kerncijfers PoC", ["storage-benchmark", "ceph"],
         "De meetpunten uit hoofdstuk 7 voor Ceph (cephadm, RGW). Details: de officiële Ceph-dashboards in deze map.",
         links=LINKS, annotations=runs_annotation("ceph"))

d.row("Clusterstatus")
d.add(stat("Gezondheid", tgt(f"max(ceph_health_status{{{C}}})"), mappings=HEALTH_MAP,
           thresholds=color_steps("green", 1, "orange", 2, "red")["steps"]), 4, 4)
d.add(stat("OSD's up / totaal", [tgt(f"sum(ceph_osd_up{{{C}}})", "up"), tgt(f"count(ceph_osd_up{{{C}}})", "totaal")],
           text_mode="value_and_name", color_mode="none", orientation="horizontal"), 4, 4)
d.add(stat("Mons in quorum", tgt(f"sum(ceph_mon_quorum_status{{{C}}})"), "none", "Tabel 7.3: 3 MON.",
           thresholds=color_steps("red", 2, "orange", 3, "green")["steps"]), 4, 4)
d.add(stat("PG's active+clean", tgt(f"max(ceph_pg_clean{{{C}}}) / max(ceph_pg_total{{{C}}})"), "percentunit",
           thresholds=color_steps("red", 0.95, "orange", 1, "green")["steps"]), 4, 4)
d.add(stat("Ruwe capaciteit gebruikt", tgt(f"max(ceph_cluster_total_used_raw_bytes{{{C}}}) / max(ceph_cluster_total_bytes{{{C}}})"),
           "percentunit", thresholds=color_steps("green", 0.75, "orange", 0.85, "red")["steps"], graph=True), 4, 4)
d.add(stat("Opslagverhouding ruw / logisch", tgt(f"system:storage_efficiency:ratio{{{C}}}"), "none",
           "TC4. Verwacht 1,5 bij EC 4+2, 3,0 bij replica 3.", decimals=2, color_mode="none"), 4, 4)

d.add(table("Pools", [
    tgt(f"max by (pool_id) (ceph_pool_stored{{{C}}})", instant=True, fmt="table"),
    tgt(f"max by (pool_id) (ceph_pool_stored_raw{{{C}}})", instant=True, fmt="table"),
    tgt(f"max by (pool_id) (ceph_pool_objects{{{C}}})", instant=True, fmt="table"),
    tgt(f"max by (pool_id) (ceph_pool_max_avail{{{C}}})", instant=True, fmt="table"),
    tgt(f"max by (pool_id, name, type, description) (ceph_pool_metadata{{{C}}})", instant=True, fmt="table")],
    "Beschermingsschema per pool (description: replica:N of ec:k+m). TC4: de RGW-data-pool hoort EC 4+2 te zijn.",
    [{"id": "merge", "options": {}},
     {"id": "organize", "options": {"excludeByName": {"Time": True, "Value #E": True, "pool_id": True},
                                    "indexByName": {"name": 0, "type": 1, "description": 2},
                                    "renameByName": {"Value #A": "stored (logisch)", "Value #B": "stored raw", "Value #C": "objecten",
                                                     "Value #D": "max beschikbaar", "description": "schema"}}},
     {"id": "sortBy", "options": {"sort": [{"field": "stored (logisch)", "desc": True}]}}],
    [col("stored (logisch)", "bytes"), col("stored raw", "bytes"), col("max beschikbaar", "bytes"), col("objecten", "short", 0)]), 12, 8)
d.add(ts("Pool I/O (client)", [
    tgt(f"sum by (name) (rate(ceph_pool_wr_bytes{{{C}}}[{RI}]) * on (pool_id) group_left (name) ceph_pool_metadata{{{C}}}) > 0", "{{name}} write"),
    tgt(f"sum by (name) (rate(ceph_pool_rd_bytes{{{C}}}[{RI}]) * on (pool_id) group_left (name) ceph_pool_metadata{{{C}}}) > 0", "{{name}} read")],
    "Bps", dashed_regex=".* read$"), 12, 8)

d.row("RADOS Gateway (S3)")
ops = {"get_obj": "GET", "put_obj": "PUT", "del_obj": "DELETE", "list_obj": "LIST", "copy_obj": "COPY"}
d.add(ts("S3-requests/s per bewerking",
         [tgt(f"sum(rate(ceph_rgw_op_{k}_ops{{{C}}}[{RI}]))", v) for k, v in ops.items()] +
         [tgt(f"sum(rate(ceph_rgw_req{{{C}}}[{RI}]))", "totaal")], "reqps",
         "Totaal = alle RGW-requests (incl. HEAD en bucket-operaties). TC6: 1.365 req/s.", dashed_regex="^totaal$"), 8)
d.add(ts("Gemiddelde latency per bewerking",
         [tgt(f"sum(rate(ceph_rgw_op_{k}_lat_sum{{{C}}}[{RI}])) / (sum(rate(ceph_rgw_op_{k}_lat_count{{{C}}}[{RI}])) > 0)", v)
          for k, v in ops.items()], "s", "RGW heeft geen latency-histogram: percentielen komen van de client."), 8)
d.add(ts("Mislukte requests/s", tgt(f"sum(rate(ceph_rgw_failed_req{{{C}}}[{RI}]))", "failed"), "reqps",
         thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 0.01}]), 8)
d.add(ts("S3-payload in/uit", [tgt(f"sum(rate(ceph_rgw_op_put_obj_bytes{{{C}}}[{RI}]))", "in (PUT)"),
                               tgt(f"sum(rate(ceph_rgw_op_get_obj_bytes{{{C}}}[{RI}]))", "uit (GET)")], "Bps"), 8)
d.add(ts("Request-wachtrij per RGW", [tgt(f"sum by (instance_id) (ceph_rgw_qlen{{{C}}})", "{{instance_id}} wachtrij"),
                                      tgt(f"sum by (instance_id) (ceph_rgw_qactive{{{C}}})", "{{instance_id}} actief")], "none",
         "Groeiende wachtrij = RGW is verzadigd (tabel 7.3: 2 RGW's).", dashed_regex=".* actief$"), 8)
d.add(ts("Lifecycle (TC5)", [tgt(f"sum(rate(ceph_rgw_lc_expire_current{{{C}}}[5m])) * 60", "expiraties/min"),
                             tgt(f"sum(rate(ceph_rgw_lc_transition_current{{{C}}}[5m])) * 60", "transities/min")], "none",
         "Lifecycle-expiratie en -transitie (bv. naar GLACIER_IR)."), 8)

d.row("OSD's")
meta = f'* on (ceph_daemon) group_left (hostname) max by (ceph_daemon, hostname) (ceph_osd_metadata{{{C}}})'
d.add(ts("Client-ops per OSD", [tgt(f"rate(ceph_osd_op_w{{{C}}}[{RI}]) {meta}", "{{ceph_daemon}} ({{hostname}}) w"),
                                tgt(f"rate(ceph_osd_op_r{{{C}}}[{RI}]) {meta}", "{{ceph_daemon}} ({{hostname}}) r")],
         "ops", "Ongelijke verdeling wijst op onbalans in de CRUSH-map.", dashed_regex=".* r$"), 8)
d.add(ts("Gemiddelde OSD-latency", [
    tgt(f"sum(rate(ceph_osd_op_w_latency_sum{{{C}}}[{RI}])) / (sum(rate(ceph_osd_op_w_latency_count{{{C}}}[{RI}])) > 0)", "write"),
    tgt(f"sum(rate(ceph_osd_op_r_latency_sum{{{C}}}[{RI}])) / (sum(rate(ceph_osd_op_r_latency_count{{{C}}}[{RI}])) > 0)", "read"),
    tgt(f"max(rate(ceph_osd_op_w_latency_sum{{{C}}}[{RI}]) / (rate(ceph_osd_op_w_latency_count{{{C}}}[{RI}]) > 0))", "write (traagste OSD)")],
    "s", "De traagste OSD bepaalt vaak de staart-latency.", dashed_regex=".*traagste.*"), 8)
d.add(ts("Commit-latency per OSD", tgt(f"ceph_osd_commit_latency_ms{{{C}}} {meta}", "{{ceph_daemon}} ({{hostname}})"), "ms"), 8)
d.add(ts("OSD-throughput", [tgt(f"sum(rate(ceph_osd_op_w_in_bytes{{{C}}}[{RI}]))", "write in"),
                            tgt(f"sum(rate(ceph_osd_op_r_out_bytes{{{C}}}[{RI}]))", "read uit")], "Bps"), 8)
d.add(ts("Ops in behandeling (wip)", tgt(f"sum by (ceph_daemon) (ceph_osd_op_wip{{{C}}})", "{{ceph_daemon}}"), "none"), 8)
d.add(ts("Uitgestelde ops (degraded/unreadable)", [
    tgt(f"sum(rate(ceph_osd_op_delayed_degraded{{{C}}}[{RI}]))", "wacht op degraded object"),
    tgt(f"sum(rate(ceph_osd_op_delayed_unreadable{{{C}}}[{RI}]))", "wacht op onleesbaar object")], "ops",
    "Client-ops die wachten tot een object hersteld is (T6)."), 8)

d.row("Herstel en dataveiligheid (TC7, H6)")
d.add(ts("Objecten degraded / misplaced / unfound", [tgt(f"max(ceph_num_objects_degraded{{{C}}})", "degraded"),
                                                     tgt(f"max(ceph_num_objects_misplaced{{{C}}})", "misplaced"),
                                                     tgt(f"max(ceph_num_objects_unfound{{{C}}})", "unfound")], "none",
         "Na uitval moet 'degraded' vanzelf naar 0. 'unfound' > 0 = mogelijk dataverlies."), 8)
pgs = ["active", "clean", "degraded", "undersized", "recovering", "backfilling", "peering", "remapped", "stale", "down", "inconsistent"]
d.add(ts("PG-toestanden", [tgt(f"max(ceph_pg_{p}{{{C}}})", p) for p in pgs] + [tgt(f"max(ceph_pg_total{{{C}}})", "totaal")],
         "none", dashed_regex="^totaal$"), 8)
d.add(ts("Herstelsnelheid", [tgt(f"sum(max by (pool_id) (ceph_pool_recovering_bytes_per_sec{{{C}}}))", "bytes/s"),
                             tgt(f"sum(max by (pool_id) (ceph_pool_recovering_objects_per_sec{{{C}}}))", "objecten/s")],
         "short", "Tijd tot 'degraded = 0' is de hersteltijd voor het testlogboek."), 8)
d.add(ts("OSD's up / in", [tgt(f"sum(ceph_osd_up{{{C}}})", "up"), tgt(f"sum(ceph_osd_in{{{C}}})", "in")], "none"), 8)
d.add(ts("Slow ops", tgt(f"max(ceph_healthcheck_slow_ops{{{C}}})", "slow ops"), "none",
         thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 1}]), 8)
d.add(ts("OSD-flags", [tgt(f"max(ceph_osd_flag_{f}{{{C}}})", f) for f in ["noout", "norebalance", "norecover", "nobackfill", "noup", "nodown"]],
         "none", "Bij een rolling upgrade (T3) zet cephadm tijdelijk 'noout'."), 8)

d.row("Hosts (node_exporter)")
host_panels(d, "ceph")

d.row("Logs")
d.add(logs("Ceph-logs: error / warn / slow", '{system="ceph"} |~ "(?i)(error|warn|fail|slow|timeout|degraded)"'), 24, 10)

d.write(sys.argv[1])
