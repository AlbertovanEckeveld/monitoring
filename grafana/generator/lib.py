"""Helpers om de PoC-dashboards (Grafana 12, schema 39) als JSON te genereren.

Gebruik: grafana/generator/build.sh  (schrijft naar grafana/dashboards/).
Kleuren zijn overal gelijk: Ceph blauw, SeaweedFS oranje, RustFS paars, loadgen grijs.
"""
import json

DS = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
COLORS = {"ceph": "#1F78C1", "seaweedfs": "#FF9830", "rustfs": "#A352CC", "loadgen": "#8E8E8E"}
SYSTEMS = "ceph|seaweedfs|rustfs"


class Dash:
    def __init__(self, uid, title, tags, description="", links=None, templating=None, annotations=None, time="now-1h"):
        self.uid, self.title, self.tags, self.description = uid, title, tags, description
        self.links = links or []
        self.templating = templating or []
        self.annotations = annotations
        self.time = time
        self.panels, self.y, self.x, self.rowh, self.nid = [], 0, 0, 0, 1

    def _id(self):
        self.nid += 1
        return self.nid

    def row(self, title):
        self.newline()
        self.panels.append({"type": "row", "title": title, "id": self._id(), "collapsed": False,
                            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": []})
        self.y += 1

    def newline(self):
        if self.x:
            self.y += self.rowh
            self.x, self.rowh = 0, 0

    def add(self, panel, w=12, h=8):
        if self.x + w > 24:
            self.newline()
        panel["id"] = self._id()
        panel["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.panels.append(panel)
        self.x += w
        self.rowh = max(self.rowh, h)
        if self.x >= 24:
            self.newline()

    def json(self):
        self.newline()
        ann = self.annotations or [{
            "builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
            "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"}]
        return {
            "uid": self.uid, "title": self.title, "tags": self.tags, "description": self.description,
            "editable": True, "graphTooltip": 1, "schemaVersion": 39, "version": 1, "refresh": "10s",
            "time": {"from": self.time, "to": "now"}, "timepicker": {}, "timezone": "browser",
            "fiscalYearStartMonth": 0, "liveNow": False, "weekStart": "",
            "links": self.links, "annotations": {"list": ann},
            "templating": {"list": self.templating}, "panels": self.panels,
        }

    def write(self, path):
        with open(path, "w") as f:
            json.dump(self.json(), f, indent=2, ensure_ascii=False)
            f.write("\n")


def runs_annotation(system=None):
    tags = ["benchmark"] + ([system] if system else [])
    return [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
             "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
            {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "orange",
             "name": "Benchmark-runs", "target": {"type": "tags", "tags": tags, "matchAny": False, "limit": 500}}]


def tgt(expr, legend="", ref="A", instant=False, fmt="time_series"):
    return {"datasource": DS, "expr": expr, "refId": ref, "legendFormat": legend or "__auto", "range": not instant,
            "instant": instant, "format": fmt}


def sys_overrides():
    return [{"matcher": {"id": "byName", "options": k},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": v}}]} for k, v in COLORS.items()]


def sys_regex_overrides():
    """Kleur op basis van het begin van de seriesnaam ('ceph GET', 'rustfs PUT', ...)."""
    return [{"matcher": {"id": "byRegexp", "options": f"^{k}.*"},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": v}}]} for k, v in COLORS.items()]


def ts(title, targets, unit="short", desc="", stack=False, max_=None, legend_calcs=("mean", "max"),
       thresholds=None, dashed_regex=None, decimals=None):
    if isinstance(targets, dict):
        targets = [targets]
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    custom = {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 8, "showPoints": "never", "spanNulls": False,
              "axisSoftMin": 0, "stacking": {"mode": "normal" if stack else "none", "group": "A"},
              "gradientMode": "none"}
    if thresholds:
        custom["thresholdsStyle"] = {"mode": "dashed"}
    d = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"},
         "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "transparent", "value": None}]}}
    if max_ is not None:
        d["max"] = max_
    if decimals is not None:
        d["decimals"] = decimals
    ov = sys_overrides() + sys_regex_overrides()
    if dashed_regex:
        ov.append({"matcher": {"id": "byRegexp", "options": dashed_regex},
                   "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}},
                                  {"id": "custom.fillOpacity", "value": 0}]})
    return {"type": "timeseries", "title": title, "description": desc, "datasource": DS, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": ov},
            "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": list(legend_calcs)},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def stat(title, targets, unit="short", desc="", thresholds=None, mappings=None, decimals=None, color_mode="background",
         text_mode="auto", graph=False, orientation="auto"):
    if isinstance(targets, dict):
        targets = [targets]
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    d = {"unit": unit, "color": {"mode": "thresholds"},
         "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "blue", "value": None}]},
         "mappings": mappings or []}
    if decimals is not None:
        d["decimals"] = decimals
    return {"type": "stat", "title": title, "description": desc, "datasource": DS, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": sys_overrides() if color_mode == "value" else []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": color_mode, "graphMode": "area" if graph else "none", "textMode": text_mode,
                        "justifyMode": "auto", "orientation": orientation, "showPercentChange": False,
                        "wideLayout": True}}


def table(title, targets, desc="", transformations=None, overrides=None):
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    d = {"custom": {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": False},
         "thresholds": {"mode": "absolute", "steps": [{"color": "transparent", "value": None}]}}
    return {"type": "table", "title": title, "description": desc, "datasource": DS, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": overrides or []},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False, "reducer": ["sum"]}},
            "transformations": transformations or []}


def barchart(title, expr, unit="short", desc="", decimals=None):
    """Instant query by (system, test) -> matrix test x system -> gegroepeerde staven."""
    d = {"unit": unit, "color": {"mode": "palette-classic"},
         "custom": {"fillOpacity": 85, "lineWidth": 0, "gradientMode": "none", "axisSoftMin": 0},
         "thresholds": {"mode": "absolute", "steps": [{"color": "transparent", "value": None}]}}
    if decimals is not None:
        d["decimals"] = decimals
    return {"type": "barchart", "title": title, "description": desc, "datasource": DS,
            "targets": [tgt(expr, instant=True, fmt="table")],
            "transformations": [{"id": "groupingToMatrix", "options": {
                "columnField": "system", "rowField": "test", "valueField": "Value", "emptyValue": "null"}}],
            "fieldConfig": {"defaults": d, "overrides": sys_overrides()},
            "options": {"orientation": "auto", "xTickLabelRotation": -30, "xTickLabelSpacing": 0,
                        "showValue": "auto", "stacking": "none", "groupWidth": 0.7, "barWidth": 0.9,
                        "barRadius": 0, "fullHighlight": False, "legend": {"displayMode": "list", "placement": "bottom"},
                        "tooltip": {"mode": "multi", "sort": "none"}}}


def text(title, content):
    return {"type": "text", "title": title, "options": {"mode": "markdown", "content": content}}


def logs(title, expr):
    return {"type": "logs", "title": title, "datasource": LOKI,
            "targets": [{"datasource": LOKI, "expr": expr, "refId": "A", "queryType": "range"}],
            "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending",
                        "enableLogDetails": True, "dedupStrategy": "none", "prettifyLogMessage": False}}


def col(name, unit=None, decimals=None, extra=None):
    props = []
    if unit:
        props.append({"id": "unit", "value": unit})
    if decimals is not None:
        props.append({"id": "decimals", "value": decimals})
    props += extra or []
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def color_steps(*steps):
    """color_steps('green', 0.75, 'orange', 0.9, 'red') -> threshold-stappen."""
    out = [{"color": steps[0], "value": None}]
    for i in range(1, len(steps), 2):
        out.append({"color": steps[i + 1], "value": steps[i]})
    return {"mode": "absolute", "steps": out}


HEALTH_MAP = [{"type": "value", "options": {
    "0": {"text": "OK", "color": "green", "index": 0},
    "1": {"text": "WARN", "color": "orange", "index": 1},
    "2": {"text": "ERROR", "color": "red", "index": 2}}}]

LINKS = [
    {"title": "Vergelijking", "type": "link", "url": "/d/storage-compare", "icon": "dashboard"},
    {"title": "Ceph", "type": "link", "url": "/d/poc-ceph", "icon": "dashboard"},
    {"title": "SeaweedFS", "type": "link", "url": "/d/poc-seaweedfs", "icon": "dashboard"},
    {"title": "RustFS", "type": "link", "url": "/d/poc-rustfs", "icon": "dashboard"},
]


def host_panels(d, system):
    """Resources per host (node_exporter), voor de per-systeem-dashboards."""
    sel = f'job="node", system="{system}"'
    dev = 'device=~"sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+"'
    net = 'device!~"lo|docker.*|veth.*|br-.*|virbr.*|cali.*|flannel.*|cni.*"'
    d.add(ts("CPU per host (zonder idle/iowait/steal)",
             tgt(f'sum by (instance) (rate(node_cpu_seconds_total{{{sel}, mode!~"idle|iowait|steal"}}[$__rate_interval]))'
                 f' / count by (instance) (node_cpu_seconds_total{{{sel}, mode="idle"}})', "{{instance}}"),
             "percentunit", max_=1), 8)
    d.add(ts("Geheugen gebruikt per host",
             tgt(f'node_memory_MemTotal_bytes{{{sel}}} - node_memory_MemAvailable_bytes{{{sel}}}', "{{instance}}"),
             "bytes"), 8)
    d.add(ts("I/O wait per host", tgt(f'avg by (instance) (rate(node_cpu_seconds_total{{{sel}, mode="iowait"}}[$__rate_interval]))',
                                      "{{instance}}"), "percentunit"), 8)
    d.add(ts("Schijfbezetting per device (io-utilisatie)",
             tgt(f'rate(node_disk_io_time_seconds_total{{{sel}, {dev}}}[$__rate_interval])', "{{instance}} {{device}}"),
             "percentunit", max_=1, desc="Dicht bij 100% = deze schijf is de bottleneck. gp3: 3.000 IOPS / 125 MiB/s per volume."), 8)
    d.add(ts("Schijf write/read per host",
             [tgt(f'sum by (instance) (rate(node_disk_written_bytes_total{{{sel}, {dev}}}[$__rate_interval]))', "{{instance}} write"),
              tgt(f'sum by (instance) (rate(node_disk_read_bytes_total{{{sel}, {dev}}}[$__rate_interval]))', "{{instance}} read")],
             "Bps", dashed_regex=".* read$"), 8)
    d.add(ts("Netwerk TX/RX per host",
             [tgt(f'sum by (instance) (rate(node_network_transmit_bytes_total{{{sel}, {net}}}[$__rate_interval]))', "{{instance}} tx"),
              tgt(f'sum by (instance) (rate(node_network_receive_bytes_total{{{sel}, {net}}}[$__rate_interval]))', "{{instance}} rx")],
             "Bps", dashed_regex=".* rx$"), 8)
