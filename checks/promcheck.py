"""Gedeelde code voor de checks per opslagsysteem (ceph_check.py, seaweedfs_check.py, rustfs_check.py).

Alleen de standaardbibliotheek van Python 3.9+ nodig. Elke check is een PromQL-query met een oordeel:
OK, WAARSCHUWING of FOUT (en INFO voor meetwaarden zonder norm). Prestatie-checks met loaded=True kijken
alleen naar de momenten waarop het systeem S3-belasting had, zodat stille minuten het gemiddelde niet drukken.

Placeholders in een query:
  $W      rate-venster (per systeem: RustFS exporteert maar elke 30 s, dus daar een ruimer venster)
  $RANGE  het hele gekozen tijdvak, voor 'kind="window"' (bv. increase(...[$RANGE]) = aantal fouten in het tijdvak)
"""
import argparse
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional
from zoneinfo import ZoneInfo

OK, WARN, FAIL, INFO = "OK", "WAARSCHUWING", "FOUT", "INFO"
RANK = {OK: 0, INFO: 0, WARN: 1, FAIL: 2}
COLOR = {OK: "\033[32m", INFO: "\033[36m", WARN: "\033[33m", FAIL: "\033[31m"}

DEVICES = 'device=~"sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+"'
TC6_RPS = 1365


# ------------------------------------------------------------------ oordelen
def at_most(ok, warn=None):
    """OK als waarde <= ok, WAARSCHUWING als <= warn, anders FOUT (zonder warn: meteen FOUT)."""
    def judge(v):
        if v <= ok:
            return OK
        return WARN if warn is not None and v <= warn else FAIL
    return judge


def at_most_warn(ok):
    """OK als waarde <= ok, anders WAARSCHUWING (nooit FOUT)."""
    return lambda v: OK if v <= ok else WARN


def at_least(ok, warn=None):
    def judge(v):
        if v >= ok:
            return OK
        return WARN if warn is not None and v >= warn else FAIL
    return judge


def between(lo, hi):
    """OK binnen [lo, hi], anders WAARSCHUWING (voor verwachte verhoudingen zoals write-amplificatie)."""
    return lambda v: OK if lo <= v <= hi else WARN


def reached(target):
    """Doel gehaald = OK, niet gehaald = INFO (niet elke run is een doel-run)."""
    return lambda v: OK if v >= target else INFO


# ------------------------------------------------------------------ check-definitie
@dataclass
class Check:
    section: str
    name: str
    expr: str
    unit: str = "n"               # n | pct | s | bytes | Bps | rps | x | cores | list
    agg: str = "last"             # last | mean | max | min  (over het tijdvak)
    judge: Optional[Callable] = None   # waarde -> status; None = INFO
    loaded: bool = False          # alleen momenten met S3-belasting meenemen
    kind: str = "range"           # range | window (één waarde over het hele tijdvak) | list (nu, rijen = probleem)
    nodata: str = INFO            # status als er geen data is
    note: str = ""                # toelichting / verwachting
    label: str = "instance"       # bij kind=list: label(s) dat de rij benoemt, bv. "component,instance"


@dataclass
class Result:
    check: Check
    status: str
    value: Optional[float] = None
    lo: Optional[float] = None
    hi: Optional[float] = None
    text: str = ""
    detail: str = ""


# ------------------------------------------------------------------ Prometheus
class PromError(Exception):
    pass


class Prom:
    def __init__(self, url, timeout=30):
        self.url, self.timeout = url.rstrip("/"), timeout

    def _get(self, path, params):
        u = f"{self.url}/api/v1/{path}?{urllib.parse.urlencode(params)}"
        try:
            with urllib.request.urlopen(u, timeout=self.timeout) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                d = json.load(e)
            except ValueError:
                raise PromError(f"HTTP {e.code} van Prometheus") from None
        except urllib.error.URLError as e:
            raise PromError(f"Prometheus niet bereikbaar op {self.url}: {e.reason}") from None
        if d.get("status") != "success":
            raise PromError(d.get("error", "onbekende fout"))
        return d["data"]["result"]

    def instant(self, expr, t):
        return self._get("query", {"query": expr, "time": t})

    def range(self, expr, start, end, step):
        return self._get("query_range", {"query": expr, "start": start, "end": end, "step": step})


# ------------------------------------------------------------------ opmaak
def _nl(s):
    """1,234.5 -> 1.234,5"""
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def _human(v, base=1024, units=("B", "KiB", "MiB", "GiB", "TiB", "PiB")):
    i = 0
    while abs(v) >= base and i < len(units) - 1:
        v, i = v / base, i + 1
    return _nl(f"{v:,.1f}") + " " + units[i]


def fmt(v, unit):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    if unit == "pct":
        return _nl(f"{v * 100:.1f}") + "%"
    if unit == "s":
        return _nl(f"{v * 1000:,.1f}") + " ms" if abs(v) < 1 else _nl(f"{v:,.2f}") + " s"
    if unit == "bytes":
        return _human(v)
    if unit == "Bps":
        return _human(v) + "/s"
    if unit == "rps":
        return _nl(f"{v:,.0f}" if v >= 100 else f"{v:,.2f}") + " req/s"
    if unit == "x":
        return _nl(f"{v:.2f}") + "×"
    if unit == "cores":
        return _nl(f"{v:.2f}") + " cores"
    return _nl(f"{v:,.0f}") if float(v).is_integer() else _nl(f"{v:,.2f}")


def parse_duration(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd])", s.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"ongeldige duur '{s}' (gebruik bv. 30m, 6h, 1d)")
    return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def parse_time(s, tz):
    s = s.strip()
    if s == "now":
        return time.time()
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%H:%M"):
        try:
            d = datetime.strptime(s, f)
        except ValueError:
            continue
        if f == "%H:%M":  # alleen een tijd: vandaag
            today = datetime.now(tz)
            d = d.replace(year=today.year, month=today.month, day=today.day)
        return d.replace(tzinfo=tz).timestamp()
    raise argparse.ArgumentTypeError(f"ongeldige tijd '{s}' (gebruik 'YYYY-MM-DD HH:MM' of 'HH:MM')")


def prom_duration(sec):
    return f"{max(int(sec), 1)}s"


# ------------------------------------------------------------------ evaluatie
def _subst(expr, w, rng):
    return expr.replace("$RANGE", rng).replace("$W", w)


def _values(series):
    out = []
    for s in series:
        for t, v in s.get("values", []):
            v = float(v)
            if not math.isnan(v) and not math.isinf(v):
                out.append((float(t), v))
    return out


def evaluate(c, prom, start, end, step, w, loaded_ts):
    rng = prom_duration(end - start)
    expr = _subst(c.expr, w, rng)

    if c.kind == "list":
        rows = prom.instant(expr, end)
        if not rows:
            return Result(c, OK, text="geen")
        names = sorted({"@".join(r["metric"].get(l, "?") for l in c.label.split(",")) for r in rows})
        return Result(c, c.judge(len(rows)) if c.judge else FAIL, text=", ".join(names), detail=f"{len(rows)} stuks")

    if c.kind == "window":
        rows = prom.instant(expr, end)
        vals = [float(r["value"][1]) for r in rows if not math.isnan(float(r["value"][1]))]
        if not vals:
            return Result(c, c.nodata, text="–", detail="geen data")
        v = sum(vals) if len(vals) > 1 else vals[0]
        return Result(c, c.judge(v) if c.judge else INFO, value=v, text=fmt(v, c.unit))

    pts = _values(prom.range(expr, start, end, step))
    if c.loaded:
        if not loaded_ts:
            return Result(c, INFO, text="–", detail="geen S3-belasting in dit tijdvak")
        pts = [(t, v) for t, v in pts if t in loaded_ts]
    if not pts:
        return Result(c, c.nodata, text="–", detail="geen data")
    vals = [v for _, v in pts]
    v = {"last": max(pts)[1], "mean": statistics.fmean(vals), "max": max(vals), "min": min(vals)}[c.agg]
    lo, hi = min(vals), max(vals)
    detail = "" if lo == hi else f"bereik {fmt(lo, c.unit)} – {fmt(hi, c.unit)}"
    return Result(c, c.judge(v) if c.judge else INFO, value=v, lo=lo, hi=hi, text=fmt(v, c.unit), detail=detail)


# ------------------------------------------------------------------ gedeelde checks
def node_checks(system, nodes, w, s3_in_expr=None, rps_expr=None, wa_range=None):
    """Host-checks via node_exporter: gelijk voor alle drie de systemen (de eerlijke meetlat)."""
    sel = f'job="node", system="{system}"'
    busy = f'mode!~"idle|iowait|steal"'
    cpu_node = (f'sum by (instance) (rate(node_cpu_seconds_total{{{sel}, {busy}}}[$W]))'
                f' / count by (instance) (node_cpu_seconds_total{{{sel}, mode="idle"}})')
    cores = f'sum(rate(node_cpu_seconds_total{{{sel}, {busy}}}[$W]))'
    lg = 'job="node", system="loadgen"'
    out = [
        Check("Gezondheid", "Storage-nodes bereikbaar (node_exporter)", f'count(up{{{sel}}} == 1)', "n",
              judge=at_least(nodes, nodes - 1), nodata=FAIL, note=f"verwacht {nodes}"),
        Check("Gezondheid", "Nodes die niet bereikbaar zijn", f'up{{{sel}}} == 0', kind="list"),
        Check("Resources onder belasting", "CPU drukste node (max)", f"max({cpu_node})", "pct", "max", at_most(0.85, 0.95),
              loaded=True, note="> 85%: CPU wordt de bottleneck"),
        Check("Resources onder belasting", "CPU-cores in gebruik (som, gemiddeld)", cores, "cores", "mean", loaded=True),
        Check("Resources onder belasting", "I/O wait (gemiddeld)",
              f'avg(rate(node_cpu_seconds_total{{{sel}, mode="iowait"}}[$W]))', "pct", "mean", at_most(0.10, 0.25), loaded=True),
        Check("Resources onder belasting", "Drukste schijf (io-utilisatie, max)",
              f'max(rate(node_disk_io_time_seconds_total{{{sel}, {DEVICES}}}[$W]))', "pct", "max", at_most(0.80, 0.95),
              loaded=True, note="dicht bij 100% = schijf is de bottleneck (gp3: 3.000 IOPS / 125 MiB/s)"),
        Check("Resources onder belasting", "Geheugen drukste node (max)",
              f'max(1 - node_memory_MemAvailable_bytes{{{sel}}} / node_memory_MemTotal_bytes{{{sel}}})', "pct", "max",
              at_most(0.85, 0.95), loaded=True),
        Check("Resources onder belasting", "Geheugen in gebruik (som, gemiddeld)",
              f'sum(node_memory_MemTotal_bytes{{{sel}}} - node_memory_MemAvailable_bytes{{{sel}}})', "bytes", "mean", loaded=True),
        Check("Meetkwaliteit", "Loadgenerator-CPU (max)",
              f'max(sum by (instance) (rate(node_cpu_seconds_total{{{lg}, {busy}}}[$W]))'
              f' / count by (instance) (node_cpu_seconds_total{{{lg}, mode="idle"}}))', "pct", "max", at_most(0.75, 0.90),
              loaded=True, note="> 90%: je meet de loadgenerator, niet het opslagsysteem (§7.8)"),
    ]
    if rps_expr:
        out.append(Check("Efficiëntie (H1)", "CPU-cores per 1.000 req/s", f"{cores} / (({rps_expr}) > 10) * 1000", "n", "mean",
                         loaded=True, note="lager = zuiniger; alleen boven 10 req/s"))
    if s3_in_expr:
        lo, hi, exp = wa_range
        out.append(Check("Efficiëntie (H1)", "Write-amplificatie (schijf / S3-payload in)",
                         f'sum(rate(node_disk_written_bytes_total{{{sel}, {DEVICES}}}[$W])) / (({s3_in_expr}) > 1e6)', "x", "mean",
                         between(lo, hi), loaded=True, note=f"verwacht {exp}; alleen bij > 1 MB/s schrijfbelasting"))
    return out


def s3_checks(rps, errors, lat_avg, lat_p99, s3_in, s3_out, extra=()):
    """Standaard S3-prestatie-checks. lat_avg / lat_p99: dict op -> expr (p99 mag ontbreken)."""
    out = [
        Check("S3-prestaties onder belasting", "Requests/s (gemiddeld)", rps, "rps", "mean", loaded=True),
        Check("S3-prestaties onder belasting", "Requests/s (piek)", rps, "rps", "max", reached(TC6_RPS), loaded=True,
              note=f"TC6-doel {fmt(TC6_RPS, 'rps')}"),
        Check("S3-prestaties onder belasting", "Foutpercentage (gemiddeld)", f"({errors}) / (({rps}) > 0)", "pct", "mean",
              at_most(0.001, 0.01), loaded=True, note="4xx/5xx; ook 404's tellen mee, controleer de client-uitvoer"),
        Check("S3-prestaties onder belasting", "Foutpercentage (slechtste moment)", f"({errors}) / (({rps}) > 0)", "pct", "max",
              at_most(0.01, 0.05), loaded=True),
    ]
    for op, e in lat_avg.items():
        out.append(Check("S3-prestaties onder belasting", f"{op}-latency gemiddeld (server)", e, "s", "mean", loaded=True))
    for op, e in (lat_p99 or {}).items():
        out.append(Check("S3-prestaties onder belasting", f"{op}-latency p99 (server, max)", e, "s", "max", loaded=True))
    out += [
        Check("S3-prestaties onder belasting", "S3-payload in (gemiddeld)", s3_in, "Bps", "mean", loaded=True),
        Check("S3-prestaties onder belasting", "S3-payload uit (gemiddeld)", s3_out, "Bps", "mean", loaded=True),
    ]
    return out + list(extra)


# ------------------------------------------------------------------ uitvoer
def _print_text(system, title, meta, results, color):
    c = (lambda s, st: f"{COLOR[st]}{s}\033[0m") if color else (lambda s, st: s)
    print(f"\n{title}")
    print("=" * len(title))
    for k, v in meta.items():
        print(f"{k:16} {v}")
    width = max(len(r.check.name) for r in results)
    order = list(dict.fromkeys(r.check.section for r in results))
    section = None
    for r in sorted(results, key=lambda r: order.index(r.check.section)):
        if r.check.section != section:
            section = r.check.section
            print(f"\n{section}\n{'-' * len(section)}")
        extra = "; ".join(x for x in (r.detail, r.check.note) if x)
        print(f"  {c(f'{r.status:12}', r.status)} {r.check.name:{width}}  {r.text:>16}  {extra}")
    counts = {s: sum(r.status == s for r in results) for s in (OK, WARN, FAIL, INFO)}
    worst = max((r.status for r in results), key=lambda s: RANK[s], default=OK)
    summary = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
    print(f"\nTotaal: {summary}  ->  {c(worst if RANK[worst] else 'OK', worst)}\n")


def run(system, title, load_expr, checks, rate_window="1m", default_nodes=4, argv=None):
    ap = argparse.ArgumentParser(
        description=f"{title}: gezondheid en prestaties uit Prometheus, met oordeel per meetpunt.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Voorbeelden:\n"
               f"  %(prog)s                                  # laatste uur, nu\n"
               f"  %(prog)s --laatste 6h\n"
               f"  %(prog)s --van '2026-12-07 14:00' --tot '2026-12-07 15:45'\n"
               f"  %(prog)s --van 14:00 --tot 15:45 --json > {system}.json\n\n"
               "Exitcode: 0 = alles OK/INFO, 1 = waarschuwing, 2 = fout, 3 = Prometheus-fout.")
    ap.add_argument("--prom", default=os.environ.get("PROM_URL", "http://16.171.182.87:9090"), help="Prometheus-URL (of PROM_URL)")
    ap.add_argument("--laatste", default="1h", help="tijdvak tot --tot, bv. 30m, 6h, 1d (standaard 1h)")
    ap.add_argument("--van", help="begin van het tijdvak, 'YYYY-MM-DD HH:MM' of 'HH:MM' (vandaag)")
    ap.add_argument("--tot", default="now", help="einde van het tijdvak (standaard nu)")
    ap.add_argument("--tz", default=os.environ.get("TZ_DISPLAY", "Europe/Amsterdam"), help="tijdzone voor --van/--tot en de uitvoer")
    ap.add_argument("--nodes", type=int, default=default_nodes, help=f"verwacht aantal storage-nodes (standaard {default_nodes})")
    ap.add_argument("--min-rps", type=float, default=1.0, help="vanaf hoeveel req/s een moment als 'belast' telt (standaard 1)")
    ap.add_argument("--json", action="store_true", help="uitvoer als JSON")
    ap.add_argument("--no-color", action="store_true")
    a = ap.parse_args(argv)

    try:
        tz = ZoneInfo(a.tz)
        end = parse_time(a.tot, tz)
        start = parse_time(a.van, tz) if a.van else end - parse_duration(a.laatste)
    except (argparse.ArgumentTypeError, KeyError, ValueError) as e:
        ap.error(str(e))
    if start >= end:
        ap.error("--van moet voor --tot liggen")
    step = max(5, int((end - start) / 1500))  # ruim onder de 11.000 punten van Prometheus

    prom = Prom(a.prom)
    try:
        load = _values(prom.range(_subst(load_expr, rate_window, prom_duration(end - start)), start, end, step))
        loaded_ts = {t for t, v in load if v > a.min_rps}
        checks = checks(a.nodes) if callable(checks) else checks
        results = []
        for c in checks:
            try:
                results.append(evaluate(c, prom, start, end, step, rate_window, loaded_ts))
            except PromError as e:
                if "niet bereikbaar" in str(e):
                    raise
                results.append(Result(c, FAIL, text="–", detail=f"queryfout: {e}"))
    except PromError as e:
        print(f"FOUT: {e}", file=sys.stderr)
        return 3

    peak = max((v for _, v in load), default=0.0)
    fmt_t = lambda t: datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d %H:%M")
    # Waarschuw als de data ruim voor het einde van het tijdvak ophoudt (Prometheus/VM uit): de
    # 'last'-waarden komen dan van het laatste, vaak onvolledige meetmoment.
    last_up = _values(prom.range('max(timestamp(up{job="node"}))', start, end, step))
    data_end = max((v for _, v in last_up), default=None)
    meta = {
        "Tijdvak": f"{fmt_t(start)} – {fmt_t(end)} ({a.tz})",
        "Belast": f"{len(loaded_ts) * step / 60:.0f} min met > {_nl(f'{a.min_rps:g}')} req/s (piek {fmt(peak, 'rps')})",
        "Prometheus": a.prom,
    }
    if data_end is None or end - data_end > 120:
        meta["LET OP"] = ("geen data in dit tijdvak" if data_end is None else
                          f"data stopt om {fmt_t(data_end)}; 'nu'-waarden komen van dat (mogelijk onvolledige) moment. "
                          "Kies --tot vóór dat tijdstip.")
    worst = max((r.status for r in results), key=lambda s: RANK[s], default=OK)

    if a.json:
        json.dump({"system": system, "start": start, "end": end, "loaded_minutes": len(loaded_ts) * step / 60,
                   "peak_rps": peak, "status": worst if RANK[worst] else OK,
                   "checks": [{"section": r.check.section, "name": r.check.name, "status": r.status, "value": r.value,
                               "min": r.lo, "max": r.hi, "text": r.text, "detail": r.detail, "note": r.check.note}
                              for r in results]}, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        _print_text(system, title, meta, results, color=sys.stdout.isatty() and not a.no_color)
    return RANK[worst]
