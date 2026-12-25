#!/usr/bin/env python3
"""
farend_status.py - status LED + SSD1306 OLED for the far-end Pi (the iperf3 / LLDP server side).

One self-contained program, run as a systemd service by farend_setup.sh. It shows what the far
end knows: link state, live and past iperf3 tests (read from the iperf3 server's own output),
and LLDP (the neighbor lldpd hears plus its frame counters).

LED (red via 330 ohm on physical pin 16 = BCM23, green via 330 ohm on pin 18 = BCM24,
cathodes to any GND pin, e.g. 14 or 20)
  Earlier wiring (green pin 15, red pin 22): --green-gpio 22 --red-gpio 25
    red solid         booted, but iperf3 is NOT listening yet (or has stopped)
    green solid       iperf3 listening, link up  -> ready for a test
    green slow blink  iperf3 listening, but no Ethernet cable connected
    green fast blink  a test is running right now
  Only a green LED wired? Use --red-gpio -1 ("green off" then means "not serving").

OLED (SSD1306 128x32, I2C bus 1, address 0x3C: pin 1 = 3V3, pin 3 = SDA, pin 5 = SCL, pin 9 = GND)
  Same style as pi_sensors.py: 21 columns x 4 rows, a page every 4 s (--page-seconds).
    1  state (READY / TEST RUNNING / NO CABLE / NOT SERVING), link, port + mode, IP address
    2  iperf3 test: live (direction, elapsed, rate now, average, bytes, client) or the last test
       (direction, duration, average, min/max, retransmits, client). UP = the tester uploads to
       this Pi, DOWN = this Pi sends to the tester.   While a test runs, this page stays up.
    3  iperf3 totals: tests, errors, data moved, best average rate
    4  LLDP neighbor: system name, port, management IP / VLAN
    5  LLDP counters: frames sent / received, discarded, ageouts, neighbors seen / lost
    6  link detail: speed/duplex/autoneg, best speed each end supports, CRC errors this end saw
    7  system: CPU temperature, load, uptime, hostname
  Enable I2C once:  sudo raspi-config nonint do_i2c 0     Check: sudo i2cdetect -y 1 (look for 3c)
  Don't run another program on the same OLED (e.g. pi_sensors.py) at the same time.

iperf3 data comes from the iperf3 server's text output, so the server must run with --forceflush
(farend_setup.sh does that). Default source: the journal of iperf3-server.service
(--iperf-unit), or a log file (--iperf-log PATH).

    sudo python3 farend_status.py --dry-run      # print LED states + OLED pages, drive nothing
    sudo python3 farend_status.py --led-test     # light each LED for 2 s
    python3 farend_status.py --oled-demo         # print every OLED page for a sample test
"""
import argparse
import json
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

COLS = 21          # characters per OLED line
ROWS = 4           # lines per page (8 px each on a 32 px display)
PAGE_SECONDS = 4
FONT_PATHS = ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "/usr/share/fonts/dejavu/DejaVuSansMono.ttf")
MODE_RE = re.compile(r"(\d+)base[^\s/]+/(?:Half|Full)")
ADDR_RE = re.compile(r"(\[[0-9a-fA-F:.]+\]|[\d.]+):(\d+)")
CRC_FILES = ("rx_crc_errors", "rx_frame_errors", "rx_length_errors")

BYTES_MULT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
BITS_TO_MBPS = {"": 1e-6, "K": 1e-3, "M": 1.0, "G": 1e3, "T": 1e6}
ACCEPT_RE = re.compile(r"^Accepted connection from (\S+), port \d+")
INT_RE = re.compile(r"^\[\s*(\d+|SUM)\]\s+([\d.]+)-([\d.]+)\s+sec\s+([\d.]+)\s+([KMGT]?)Bytes"
                    r"\s+([\d.]+)\s+([KMGT]?)bits/sec(?:\s+(\d+))?")


# ---------------------------------------------------------------- small helpers
def run(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def sysfs(iface, name):
    try:
        return Path(f"/sys/class/net/{iface}/{name}").read_text().strip()
    except OSError:
        return None


def to_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def ss(tokens):
    return run(["ss", "-H"] + tokens)


def read_state(iface, port):
    """(listening, test_active, carrier) - from `ss`, so the iperf3 port is never touched."""
    listening = bool(ss(["-ltn", "sport", "=", f":{port}"]).strip())
    active = bool(ss(["-tn", "state", "established", "sport", "=", f":{port}"]).strip())
    return listening, active, sysfs(iface, "carrier") == "1"


def pick_mode(listening, active, carrier):
    if not listening:
        return "down"
    if active:
        return "busy"
    if not carrier:
        return "nolink"
    return "ready"


def client_ips(port):
    ips = []
    for line in ss(["-tn", "state", "established", "sport", "=", f":{port}"]).splitlines():
        for ip, p in ADDR_RE.findall(line):
            if p != str(port) and ip.strip("[]") not in ips:
                ips.append(ip.strip("[]"))
    return ips


def ethtool_info(iface):
    """Speed/duplex/autoneg plus the best speed each end supports."""
    d = {"speed": None, "duplex": None, "autoneg": None, "local_max": 0, "partner_max": 0}
    keymap = {"Supported link modes": "local_max", "Link partner advertised link modes": "partner_max"}
    key = None
    for line in run(["ethtool", iface]).splitlines():
        m = re.match(r"^\t([^\t:]+):\s*(.*)$", line)
        if m:
            k, v = m.group(1).strip(), m.group(2)
            key = keymap.get(k)
            if key:
                d[key] = max([d[key]] + [int(x) for x in MODE_RE.findall(v)])
            elif k == "Speed":
                mm = re.match(r"(\d+)Mb/s", v)
                d["speed"] = int(mm.group(1)) if mm else None
            elif k == "Duplex":
                d["duplex"] = v.strip()
            elif k == "Auto-negotiation":
                d["autoneg"] = v.strip().lower()
        elif key and line.startswith("\t"):
            d[key] = max([d[key]] + [int(x) for x in MODE_RE.findall(line)])
    return d


def fmt_bytes(n):
    n = float(n or 0)
    if n >= 1e12:
        return f"{n / 1e12:.1f}TB"
    if n >= 1e9:
        return f"{n / 1e9:.1f}GB"
    return f"{n / 1e6:.0f}MB"


# ---------------------------------------------------------------- iperf3 server output
class IperfWatcher(threading.Thread):
    """Follows the iperf3 server's text output (journal or log file) and keeps per-test and
    running totals. Built against real iperf3 3.16 server output (forward, reverse, -P N)."""

    def __init__(self, unit="iperf3-server", logfile=None):
        super().__init__(daemon=True, name="iperf-watch")
        self.unit, self.logfile = unit, logfile
        self.lock = threading.Lock()
        self.tests = self.errors = self.lines_seen = 0
        self.total_bytes, self.best = 0.0, 0.0
        self.live = self.last = None
        self.source_ok, self.source_err = False, ""
        self._cur = None
        self._proc = None
        self._stop_evt = threading.Event()

    # ---- parsing -------------------------------------------------------------
    @staticmethod
    def _agg(rec):
        """One interval: {stream: (mbps, bytes)} -> (mbps, bytes); the [SUM] row wins."""
        if "SUM" in rec:
            return rec["SUM"]
        return sum(v[0] for v in rec.values()), sum(v[1] for v in rec.values())

    def feed(self, line):
        line = line.rstrip("\r\n")
        with self.lock:
            self.lines_seen += 1
            m = ACCEPT_RE.match(line)
            if m:
                if self._cur:
                    self._finish()
                self._cur = {"client": m.group(1), "dir": None, "start": time.time(),
                             "ivals": {}, "summ": {}, "err": False}
                self._update_live()
                return
            if line.startswith("Server listening on"):
                if self._cur:
                    self._finish()
                return
            if "iperf3: error" in line or "the client has terminated" in line:
                if self._cur:
                    self._cur["err"] = True
                else:
                    self.errors += 1
                return
            cur = self._cur
            if not cur:
                return
            if line.startswith("[ ID]"):
                if "Retr" in line:                 # the Retr column only exists when we are sending
                    cur["dir"] = "DOWN"
                return
            m = INT_RE.match(line)
            if not m:
                return
            sid, s, e, val, bu, rate, ru, retr = m.groups()
            s, e = float(s), float(e)
            nbytes = float(val) * BYTES_MULT[bu]
            mbps = float(rate) * BITS_TO_MBPS[ru]
            tail = line.rstrip()
            role = "sender" if tail.endswith("sender") else "receiver" if tail.endswith("receiver") else None
            if role:
                cur["summ"][(sid, role)] = {"secs": e, "bytes": nbytes, "mbps": mbps,
                                            "retr": int(retr) if retr is not None else None}
            elif e - s >= 0.5:                      # skip iperf3's tiny trailing fragment
                cur["ivals"].setdefault((s, e), {})[sid] = (mbps, nbytes)
                self._update_live()

    def _update_live(self):
        cur = self._cur
        total, t, mbps = 0.0, 0.0, None
        for (s, e), rec in sorted(cur["ivals"].items()):
            mbps, nbytes = self._agg(rec)
            total += nbytes
            t = e
        self.live = {"client": cur["client"], "dir": cur["dir"] or "UP", "start": cur["start"],
                     "t": t, "mbps": mbps, "bytes": total}

    def _finish(self):
        cur, self._cur, self.live = self._cur, None, None
        ivals = [self._agg(rec) for _, rec in sorted(cur["ivals"].items())]
        rates = [m for m, _ in ivals]
        want = "sender" if cur["dir"] == "DOWN" else "receiver"
        summ = cur["summ"]
        roles = [want] if any(r == want for _, r in summ) else sorted({r for _, r in summ})
        recs = {sid: v for (sid, role), v in summ.items() if roles and role == roles[0]}
        final = None
        if "SUM" in recs:
            final = recs["SUM"]
        elif recs:
            retrs = [v["retr"] for v in recs.values() if v["retr"] is not None]
            final = {"secs": max(v["secs"] for v in recs.values()),
                     "bytes": sum(v["bytes"] for v in recs.values()),
                     "mbps": sum(v["mbps"] for v in recs.values()),
                     "retr": sum(retrs) if retrs else None}
        if final:
            secs, nbytes, avg, retr = final["secs"], final["bytes"], final["mbps"], final["retr"]
        else:                                        # no summary: the test was cut short
            secs = max((e for (s, e) in cur["ivals"]), default=0.0)
            nbytes = sum(b for _, b in ivals)
            avg = nbytes * 8 / 1e6 / secs if secs else 0.0
            retr = None
        aborted = final is None or cur["err"]
        self.last = {"client": cur["client"], "dir": cur["dir"] or "UP", "secs": secs, "bytes": nbytes,
                     "avg": avg, "min": min(rates) if rates else avg, "max": max(rates) if rates else avg,
                     "retr": retr, "aborted": aborted, "t": time.time()}
        self.tests += 1
        self.total_bytes += nbytes
        if aborted:
            self.errors += 1
        else:
            self.best = max(self.best, avg)

    def snapshot(self):
        with self.lock:
            live = dict(self.live, elapsed=time.time() - self.live["start"]) if self.live else None
            return {"source_ok": self.source_ok, "source_err": self.source_err,
                    "lines_seen": self.lines_seen, "tests": self.tests, "errors": self.errors,
                    "total_bytes": self.total_bytes, "best": self.best, "live": live,
                    "last": dict(self.last) if self.last else None}

    # ---- sources -------------------------------------------------------------
    def run(self):
        while not self._stop_evt.is_set():
            try:
                self._tail_file() if self.logfile else self._follow_journal()
            except Exception as e:                   # keep trying; show why on the OLED
                with self.lock:
                    self.source_ok, self.source_err = False, repr(e)[:40]
            self._stop_evt.wait(5)

    def _follow_journal(self):
        try:
            self._proc = subprocess.Popen(["journalctl", "-u", self.unit, "-f", "-n", "0", "-o", "cat",
                                           "--no-pager"], stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, text=True)
        except FileNotFoundError:
            with self.lock:
                self.source_ok, self.source_err = False, "journalctl missing"
            self._stop_evt.wait(30)
            return
        with self.lock:
            self.source_ok, self.source_err = True, ""
        for line in self._proc.stdout:
            if self._stop_evt.is_set():
                break
            self.feed(line)

    def _tail_file(self):
        path, first = Path(self.logfile), True
        while not self._stop_evt.is_set():
            try:
                f = open(path, "r", errors="replace")
            except OSError:
                with self.lock:
                    self.source_ok, self.source_err = False, "log not found"
                self._stop_evt.wait(2)
                continue
            with f:
                if first:
                    f.seek(0, 2)                     # only new output, not history
                    first = False
                with self.lock:
                    self.source_ok, self.source_err = True, ""
                while not self._stop_evt.is_set():
                    line = f.readline()
                    if line:
                        self.feed(line)
                        continue
                    try:
                        if path.stat().st_size < f.tell():   # truncated or rotated: reopen
                            break
                    except OSError:
                        break
                    self._stop_evt.wait(0.2)

    def stop(self):
        self._stop_evt.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


# ---------------------------------------------------------------- LLDP (lldpd)
def _aslist(x):
    if isinstance(x, list):
        return x
    return [] if x in (None, "") else [x]


def _entries(data, iface):
    """Yield the dict that lldpcli reports for `iface` (it uses a dict, or a list when several)."""
    lldp = data.get("lldp") if isinstance(data, dict) else None
    for lw in _aslist(lldp):
        if not isinstance(lw, dict):
            continue
        for entry in _aslist(lw.get("interface")):
            if isinstance(entry, dict) and isinstance(entry.get(iface), dict):
                yield entry[iface]


def parse_lldp_neighbors(text, iface):
    try:
        data = json.loads(text)
    except ValueError:
        return []
    out = []
    for nb in _entries(data, iface):
        chassis = nb.get("chassis") or {}
        name, cinfo = None, {}
        if isinstance(chassis, dict):
            if isinstance(chassis.get("id"), dict) and "type" in chassis["id"]:
                cinfo = chassis                       # chassis without a system name
            elif chassis:
                name, cinfo = next(iter(chassis.items()))
                cinfo = cinfo if isinstance(cinfo, dict) else {}
        cid = cinfo.get("id", {}).get("value") if isinstance(cinfo.get("id"), dict) else None
        mgmt = (_aslist(cinfo.get("mgmt-ip")) or [None])[0]
        port = nb.get("port") if isinstance(nb.get("port"), dict) else {}
        pid = port.get("id", {}).get("value") if isinstance(port.get("id"), dict) else None
        ptype = port.get("id", {}).get("type") if isinstance(port.get("id"), dict) else None
        pdescr = port.get("descr")
        pname = pdescr if (ptype == "mac" and pdescr) else (pid or pdescr)   # a MAC makes a poor port label
        vl = (_aslist(nb.get("vlan")) or [None])[0]
        out.append({"name": name or cid, "chassis_id": cid, "mgmt": mgmt, "port_id": pid, "port_name": pname,
                    "port_descr": pdescr, "ttl": port.get("ttl"),
                    "vlan": vl.get("vlan-id") if isinstance(vl, dict) else None, "age": nb.get("age")})
    return out


def _num(v):
    if isinstance(v, dict):                           # lldpcli nests counters: {"tx": {"tx": "4"}}
        v = next(iter(v.values()), 0)
    return to_int(v)


def parse_lldp_stats(text, iface):
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    for entry in _entries(data, iface):
        return {k: _num(entry.get(k)) for k in ("tx", "rx", "rx_discarded_cnt", "rx_unrecognized_cnt",
                                                "ageout_cnt", "insert_cnt", "delete_cnt")}
    return {}


def lldp_info(iface):
    """{'ok','err','neighbors','stats'} from lldpcli (needs lldpd running; root)."""
    if not shutil.which("lldpcli"):
        return {"ok": False, "err": "lldpcli missing", "neighbors": [], "stats": {}}
    try:
        n = subprocess.run(["lldpcli", "-f", "json", "show", "neighbors", "ports", iface, "details"],
                           capture_output=True, text=True, timeout=4)
        st = subprocess.run(["lldpcli", "-f", "json", "show", "statistics", "ports", iface],
                            capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False, "err": "lldpcli failed", "neighbors": [], "stats": {}}
    if n.returncode != 0 and st.returncode != 0:
        return {"ok": False, "err": "lldpd not running", "neighbors": [], "stats": {}}
    return {"ok": True, "err": "", "neighbors": parse_lldp_neighbors(n.stdout, iface),
            "stats": parse_lldp_stats(st.stdout, iface)}


# ---------------------------------------------------------------- state collector
class FarEnd:
    """Polled every 0.5 s by the main loop; snapshot() is read by the OLED thread."""

    def __init__(self, iface, port, watcher=None, lldp=True):
        self.iface, self.port, self.watcher, self.lldp = iface, port, watcher, lldp
        self.lock = threading.Lock()
        self.tests = 0
        self.last = None                       # ss-based summary (fallback when there is no iperf3 log)
        self._busy_since = self._idle_since = None
        self._peak, self._client = [0.0, 0.0], None
        self._prev = None                      # (rx_bytes, tx_bytes, t) for rates
        self._rates = (0.0, 0.0)
        self._crc_base, self._carrier_prev = None, None
        self._flaps0 = to_int(sysfs(iface, "carrier_changes"))
        self._link, self._link_t = {}, 0.0
        self._ip, self._ip_t = "", 0.0
        self._lldp, self._lldp_t = {"ok": False, "err": "starting", "neighbors": [], "stats": {}}, 0.0
        self._snap = {}

    def _crc_now(self):
        return sum(to_int(sysfs(self.iface, f"statistics/{n}")) for n in CRC_FILES)

    def poll(self):
        now = time.time()
        listening, active, carrier = read_state(self.iface, self.port)
        mode = pick_mode(listening, active, carrier)

        rx = to_int(sysfs(self.iface, "statistics/rx_bytes"))
        tx = to_int(sysfs(self.iface, "statistics/tx_bytes"))
        if self._prev and now > self._prev[2]:
            dt = now - self._prev[2]
            self._rates = (max(0, rx - self._prev[0]) * 8 / dt / 1e6,
                           max(0, tx - self._prev[1]) * 8 / dt / 1e6)
        self._prev = (rx, tx, now)

        # CRC errors seen by THIS end's receiver since the link last came up
        if carrier and not self._carrier_prev:
            self._crc_base = self._crc_now()
        self._carrier_prev = carrier
        crc = max(0, self._crc_now() - self._crc_base) if (carrier and self._crc_base is not None) else 0

        # ss-based test bookkeeping (fallback); a gap shorter than 3 s is the same test
        clients = client_ips(self.port) if active else []
        if active:
            self._idle_since = None
            if self._busy_since is None:
                self._busy_since, self._peak, self._client = now, [0.0, 0.0], None
                self.tests += 1
            self._peak = [max(self._peak[0], self._rates[0]), max(self._peak[1], self._rates[1])]
            if clients:
                self._client = clients[0]
        elif self._busy_since is not None:
            self._idle_since = self._idle_since or now
            if now - self._idle_since >= 3.0:
                self.last = {"secs": int(self._idle_since - self._busy_since), "client": self._client,
                             "peak_rx": self._peak[0], "peak_tx": self._peak[1]}
                self._busy_since = self._idle_since = None

        if now - self._link_t > 2.0:
            self._link, self._link_t = ethtool_info(self.iface), now
        if now - self._ip_t > 5.0:
            out = run(["ip", "-4", "-br", "addr", "show", self.iface]).split()
            self._ip, self._ip_t = (out[2] if len(out) > 2 else ""), now
        if self.lldp and now - self._lldp_t > 5.0:
            self._lldp, self._lldp_t = lldp_info(self.iface), now

        try:
            uptime = float(Path("/proc/uptime").read_text().split()[0])
            load = Path("/proc/loadavg").read_text().split()[0]
        except (OSError, ValueError, IndexError):
            uptime, load = 0.0, "-"
        net_mode = "-" if not self._ip else ("DIRECT" if self._ip.startswith("192.168.77.1/") else "LAN")
        link = self._link
        snap = {"mode": mode, "iface": self.iface, "port": self.port, "ip": self._ip, "net_mode": net_mode,
                "carrier": carrier, "speed": link.get("speed") if carrier else None,
                "duplex": link.get("duplex") if carrier else None, "autoneg": link.get("autoneg"),
                "local_max": link.get("local_max", 0), "partner_max": link.get("partner_max", 0) if carrier else 0,
                "rx": self._rates[0], "tx": self._rates[1], "client": self._client,
                "busy_secs": int(now - self._busy_since) if self._busy_since else 0,
                "tests": self.tests, "last": self.last, "crc": crc,
                "drops": max(0, to_int(sysfs(self.iface, "carrier_changes")) - self._flaps0),
                "temp": sysfs_zone(), "load": load, "uptime": uptime, "hostname": socket.gethostname(),
                "iperf": self.watcher.snapshot() if self.watcher else None, "lldp": self._lldp}
        with self.lock:
            self._snap = snap
        return mode

    def snapshot(self):
        with self.lock:
            return dict(self._snap)


def sysfs_zone():
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()) / 1000
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- LED
class Leds:
    def __init__(self, green, red, dry_run=False):
        self.dry, self.g, self.r = dry_run, None, None
        if dry_run:
            return
        from gpiozero import LED  # imported here so --dry-run works anywhere
        self.g = LED(green) if green >= 0 else None
        self.r = LED(red) if red >= 0 else None

    def set(self, mode):
        if self.dry:
            print(f"[{time.strftime('%H:%M:%S')}] led: {mode}", flush=True)
            return
        g, r = self.g, self.r
        if r:
            r.on() if mode == "down" else r.off()
        if g:
            if mode == "ready":
                g.on()
            elif mode == "nolink":
                g.blink(on_time=0.5, off_time=0.5)
            elif mode == "busy":
                g.blink(on_time=0.1, off_time=0.1)
            else:
                g.off()

    def off(self):
        for led in (self.g, self.r):
            if led:
                led.off()


# ---------------------------------------------------------------- OLED
def _line(v, nd=1):
    return "-" if v is None else f"{v:.{nd}f}"


def is_busy(s):
    return s.get("mode") == "busy" or bool((s.get("iperf") or {}).get("live"))


def compose_pages(s):
    """Far-end snapshot -> list of pages (each <= ROWS lines of <= COLS characters)."""
    mode = s.get("mode", "down")
    head = {"down": "IPERF3 NOT SERVING", "ready": "FAR-END READY",
            "nolink": "FAR-END: NO CABLE", "busy": "TEST RUNNING"}.get(mode, "FAR-END")
    if s.get("carrier"):
        dup = {"Full": "FULL", "Half": "HALF"}.get(s.get("duplex"), "?")
        linkline = f"LINK {s.get('speed') or '?'}M {dup}"
    else:
        linkline = "LINK: NONE"
    p1 = [head, linkline, f"if:{s.get('iface')} {s.get('net_mode', '-')}", s.get("ip") or "no IP address"]

    # ---- page 2: the iperf3 test (live, last, or the ss-based fallback)
    ip = s.get("iperf") or {}
    live, last = ip.get("live"), ip.get("last")
    if live:
        avg = live["bytes"] * 8 / 1e6 / live["t"] if live.get("t") else None
        p2 = [f"IPERF3 {live['dir']} {int(live.get('elapsed', 0))}s",
              f"now {_line(live.get('mbps'))} Mb/s",
              f"avg {_line(avg)} {fmt_bytes(live['bytes'])}",
              f"from {live['client']}"]
    elif mode == "busy":                              # busy but no iperf3 log lines: show what ss/sysfs see
        p2 = ["TEST RUNNING", f"from {s.get('client') or '?'}",
              f"RX {s.get('rx', 0):.1f} TX {s.get('tx', 0):.1f}Mb/s",
              f"{s.get('busy_secs', 0)}s  tests:{s.get('tests', 0)}"]
    elif last:
        p2 = [f"LAST {last['dir']} {last['secs']:.0f}s" + (" ABORT" if last.get("aborted") else ""),
              f"avg {last['avg']:.1f} Mb/s",
              f"min{last['min']:.0f} max{last['max']:.0f}Mb/s",
              (f"retr {last['retr']} {last['client']}" if last.get("retr") is not None else last["client"])]
    elif s.get("last"):
        l2 = s["last"]
        p2 = ["LAST TEST", f"{l2['secs']}s {l2.get('client') or '?'}",
              f"peak RX{l2['peak_rx']:.0f} TX{l2['peak_tx']:.0f}Mb/s", f"tests this boot: {s.get('tests', 0)}"]
    else:
        p2 = ["NO TEST YET", "waiting for tester", f"iperf3 on :{s.get('port')}", ""]

    # ---- page 3: iperf3 totals
    if ip and not ip.get("source_ok"):
        p3 = ["IPERF3 LOG", "not available", ip.get("source_err") or "starting", "see README"]
    elif ip:
        hint = "no log lines yet" if (ip.get("lines_seen", 0) == 0 and s.get("tests", 0) > 0) else \
            f"best {ip.get('best', 0):.0f} Mb/s"
        p3 = ["IPERF3 TOTALS", f"tests {ip.get('tests', 0)} err {ip.get('errors', 0)}",
              f"data {fmt_bytes(ip.get('total_bytes', 0))}", hint]
    else:
        p3 = ["IPERF3 TOTALS", "log watching off", "", ""]

    # ---- pages 4-5: LLDP
    ll = s.get("lldp") or {}
    nbs, st = ll.get("neighbors") or [], ll.get("stats") or {}
    if not ll.get("ok"):
        p4 = ["LLDP", "lldpd not available", ll.get("err") or "", ""]
        p5 = ["LLDP STATS", "no data", "", ""]
    else:
        if nbs:
            n = nbs[0]
            head4 = "LLDP NEIGHBOR" + (f"S {len(nbs)}" if len(nbs) > 1 else "")
            where = n.get("mgmt") or n.get("chassis_id") or ""
            if n.get("vlan"):
                where = f"{where} v{n['vlan']}"
            p4 = [head4, n.get("name") or "?", f"port {n.get('port_name') or '?'}", where]
        else:
            p4 = ["LLDP NEIGHBOR", "none heard", f"tx {st.get('tx', 0)} frames", f"as {s.get('hostname')}"]
        ttl = nbs[0].get("ttl") if nbs else None
        p5 = ["LLDP STATS", f"tx {st.get('tx', 0)} rx {st.get('rx', 0)}",
              f"discard {st.get('rx_discarded_cnt', 0)} ageout {st.get('ageout_cnt', 0)}",
              f"seen {st.get('insert_cnt', 0)} lost {st.get('delete_cnt', 0)}" + (f" ttl{ttl}" if ttl else "")]

    # ---- page 6: link detail
    if s.get("carrier"):
        p6 = ["LINK DETAIL",
              f"{s.get('speed') or '?'}M {s.get('duplex') or '?'} an:{s.get('autoneg') or '?'}",
              f"us {s.get('local_max', 0)}M peer {s.get('partner_max', 0)}M",
              f"CRC {s.get('crc', 0)} drops {s.get('drops', 0)}"]
    else:
        p6 = ["LINK DETAIL", "NO CABLE", f"us {s.get('local_max', 0)}M", f"drops {s.get('drops', 0)}"]

    # ---- page 7: system
    up = int(s.get("uptime", 0))
    h, rem = divmod(up, 3600)
    m, sec = divmod(rem, 60)
    p7 = ["SYSTEM", f"CPU {_line(s.get('temp'))}C load {s.get('load', '-')}", f"up {h}:{m:02d}:{sec:02d}",
          s.get("hostname") or ""]
    return [[ln[:COLS] for ln in page[:ROWS]] for page in (p1, p2, p3, p4, p5, p6, p7)]


def pick_font():
    """Keep pi_sensors' look (Pillow's default bitmap font). Newer Pillow ships a scalable,
    proportional default that can overflow 128 px - then use a fixed-pitch font instead."""
    from PIL import ImageFont
    font = ImageFont.load_default()
    if isinstance(font, ImageFont.FreeTypeFont):
        for path in FONT_PATHS:
            try:
                return ImageFont.truetype(path, 9)
            except OSError:
                continue
    return font


def draw_lines(draw, lines, font):
    """4 rows on an 8 px pitch. Bitmap font: same call as pi_sensors. Scalable font: anchor each
    line by its baseline, otherwise the font's top padding pushes the 4th row off the screen."""
    from PIL import ImageFont
    scalable = isinstance(font, ImageFont.FreeTypeFont)
    for i, text in enumerate(lines[:ROWS]):
        if scalable:
            draw.text((0, i * 8 + 7), text, fill="white", font=font, anchor="ls")
        else:
            draw.text((0, i * 8), text, fill="white", font=font)


class OledThread(threading.Thread):
    def __init__(self, get_snapshot, address=0x3C, port=1, dry_run=False, page_seconds=PAGE_SECONDS):
        super().__init__(daemon=True, name="oled")
        self.get_snapshot, self.address, self.port, self.dry = get_snapshot, address, port, dry_run
        self.page_seconds = page_seconds
        self.device = self.font = None
        self._stop_evt = threading.Event()
        self._warned = False

    def _open(self):
        if self.dry:
            return True
        try:
            from luma.core.interface.serial import i2c
            from luma.oled.device import ssd1306
        except ImportError:
            print("[oled] luma.oled not installed - OLED disabled "
                  "(sudo apt install python3-luma.oled, or pip install --break-system-packages luma.oled)",
                  file=sys.stderr, flush=True)
            return None
        try:
            self.device = ssd1306(i2c(port=self.port, address=self.address), width=128, height=32)
            self.font = pick_font()
            print(f"[oled] SSD1306 on i2c-{self.port} @ {self.address:#04x}", flush=True)
            return True
        except Exception as e:      # no I2C bus / display not wired yet
            if not self._warned:
                print(f"[oled] not available ({e}); will keep retrying quietly", file=sys.stderr, flush=True)
                self._warned = True
            return False

    def _draw(self, lines):
        if self.dry:
            print("[oled] | " + " | ".join(f"{ln:<{COLS}}" for ln in lines), file=sys.stderr, flush=True)
            return
        from luma.core.render import canvas
        with canvas(self.device) as draw:
            draw_lines(draw, lines, self.font)

    def run(self):
        while not self._stop_evt.is_set():
            ok = self._open()
            if ok is None:
                return                                  # library missing: give up
            if ok:
                break
            self._stop_evt.wait(30)
        page, flipped, last_busy, last_mode = 0, 0.0, None, None
        while not self._stop_evt.is_set():
            try:
                s = self.get_snapshot()
                if s:
                    pages = compose_pages(s)
                    now = time.time()
                    busy = is_busy(s)
                    if busy != last_busy or s["mode"] != last_mode:
                        # test starts or ends -> iperf3 page (live, then its summary); otherwise page 1
                        page = 1 if (busy or last_busy) else 0
                        flipped, last_busy, last_mode = now, busy, s["mode"]
                    elif busy:
                        page = 1                         # stay on the iperf3 page while a test runs
                    elif now - flipped >= self.page_seconds:
                        page, flipped = page + 1, now
                    page %= len(pages)
                    self._draw(pages[page])
            except Exception as e:                      # I2C hiccup: keep going
                print(f"[oled] {e}", file=sys.stderr, flush=True)
                time.sleep(5)
            self._stop_evt.wait(1.0)
        if self.device:
            self.device.clear()

    def stop(self):
        self._stop_evt.set()


def oled_demo():
    base = {"iface": "eth0", "port": 5201, "ip": "192.168.77.1/24", "net_mode": "DIRECT", "carrier": True,
            "speed": 1000, "duplex": "Full", "autoneg": "on", "local_max": 1000, "partner_max": 1000,
            "rx": 93.4, "tx": 1.2, "client": "192.168.77.23", "busy_secs": 7, "tests": 6, "last": None,
            "crc": 0, "drops": 0, "temp": 47.2, "load": "0.12", "uptime": 4523.0, "hostname": "farend",
            "mode": "ready",
            "iperf": {"source_ok": True, "source_err": "", "lines_seen": 120, "tests": 6, "errors": 1,
                      "total_bytes": 6.4e9, "best": 941.0, "live": None,
                      "last": {"client": "192.168.77.23", "dir": "DOWN", "secs": 10.0, "bytes": 1.17e9,
                               "avg": 938.2, "min": 930.0, "max": 941.0, "retr": 0, "aborted": False}},
            "lldp": {"ok": True, "err": "", "neighbors": [
                {"name": "cabletester", "chassis_id": "dc:a6:32:11:22:33", "mgmt": "192.168.77.23",
                 "port_id": "enx00e04c680001", "port_name": "enx00e04c680001", "port_descr": "eth1", "ttl": "120", "vlan": None, "age": "0 day, 00:04:11"}],
                     "stats": {"tx": 812, "rx": 790, "rx_discarded_cnt": 0, "rx_unrecognized_cnt": 0,
                               "ageout_cnt": 0, "insert_cnt": 1, "delete_cnt": 0}}}
    live = dict(base, mode="busy", iperf=dict(base["iperf"], live={
        "client": "192.168.77.23", "dir": "UP", "start": 0, "t": 4.0, "mbps": 94.1,
        "bytes": 47.0e6, "elapsed": 4.6}))
    nolog = dict(base, iperf=dict(base["iperf"], source_ok=False, source_err="journalctl missing"),
                 lldp={"ok": True, "err": "", "neighbors": [], "stats": {"tx": 12, "rx": 0}})
    for title, snap in (("test running (iperf3 UP)", live), ("idle after a DOWN test", base),
                        ("iperf3 log unavailable, no LLDP neighbor", nolog)):
        print(f"##### {title}")
        for i, page in enumerate(compose_pages(snap), 1):
            print(f"--- page {i} ---")
            for ln in page:
                print(f"|{ln:<{COLS}}|")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Status LED + OLED for the far-end (iperf3 / LLDP server) Pi")
    ap.add_argument("--iface", default="eth0", help="port the cable plugs into")
    ap.add_argument("--port", type=int, default=5201, help="iperf3 server port")
    ap.add_argument("--iperf-unit", default="iperf3-server", help="systemd unit whose journal has the iperf3 output")
    ap.add_argument("--iperf-log", metavar="PATH", help="read iperf3 server output from this file instead of the journal")
    ap.add_argument("--no-iperf-watch", action="store_true", help="don't parse iperf3 output (LED/ss state only)")
    ap.add_argument("--no-lldp", action="store_true", help="don't query lldpd")
    ap.add_argument("--green-gpio", type=int, default=24, help="BCM pin (default 24 = physical 18)")
    ap.add_argument("--red-gpio", type=int, default=23, help="BCM pin (default 23 = physical 16); -1 = none")
    ap.add_argument("--no-led", action="store_true", help="don't drive the LEDs")
    ap.add_argument("--no-oled", action="store_true", help="don't drive the OLED")
    ap.add_argument("--oled-addr", default="0x3C", help="OLED I2C address (default 0x3C)")
    ap.add_argument("--oled-port", type=int, default=1, help="I2C bus number (default 1)")
    ap.add_argument("--page-seconds", type=int, default=PAGE_SECONDS, help="seconds per OLED page (default 4)")
    ap.add_argument("--dry-run", action="store_true", help="print LED states and OLED pages, drive no hardware")
    ap.add_argument("--oled-dry-run", action="store_true", help="print only the OLED pages to stderr")
    ap.add_argument("--led-test", action="store_true", help="light each LED for 2 s and exit")
    ap.add_argument("--oled-demo", action="store_true", help="print every OLED page for sample tests and exit")
    args = ap.parse_args()

    if args.oled_demo:
        oled_demo()
        return 0

    leds = None
    if not args.no_led:
        try:
            leds = Leds(args.green_gpio, args.red_gpio, args.dry_run)
        except ImportError:
            print("gpiozero missing - LEDs disabled (sudo apt install python3-gpiozero python3-lgpio)",
                  file=sys.stderr)

    if args.led_test:
        if not leds:
            return 1
        for name, led in (("GREEN", leds.g), ("RED", leds.r)):
            if led:
                print(f"{name} on for 2 s ...")
                led.on()
                time.sleep(2)
                led.off()
        return 0

    if not shutil.which("ss"):
        print("WARNING: 'ss' not found - iperf3 state can't be detected (sudo apt install iproute2)",
              file=sys.stderr, flush=True)
    watcher = None
    if not args.no_iperf_watch:
        watcher = IperfWatcher(args.iperf_unit, args.iperf_log)
        watcher.start()
    fe = FarEnd(args.iface, args.port, watcher, lldp=not args.no_lldp)
    oled = None
    if not args.no_oled:
        oled = OledThread(fe.snapshot, address=int(args.oled_addr, 0), port=args.oled_port,
                          dry_run=args.dry_run or args.oled_dry_run, page_seconds=args.page_seconds)

    def bye(*_):
        if leds:
            leds.off()
        if watcher:
            watcher.stop()
        if oled:
            oled.stop()
            oled.join(3)
        sys.exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)

    if leds:
        leds.set("down")            # booted, not serving yet
    last = "down"
    fe.poll()
    if oled:
        oled.start()
    while True:
        mode = fe.poll()
        if mode != last:
            if leds:
                leds.set(mode)
            last = mode
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
