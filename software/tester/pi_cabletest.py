#!/usr/bin/env python3
"""
pi_cabletest.py - software-only Ethernet cable / link health tester.

Core engine, OLED pages and command-line front end. The web dashboard / GPIO button
front end is cabletester_server.py, which imports this module (keep both in one folder).

Runs on a stock Raspberry Pi OS install. Python stdlib only.
Shells out to: ethtool, ip, ping (required); iperf3, tcpdump (optional).

    sudo apt install ethtool iperf3 tcpdump
    sudo python3 pi_cabletest.py                      # 20 s soak against default gateway
    sudo python3 pi_cabletest.py -d 60 -t 192.168.1.1
    sudo python3 pi_cabletest.py --iperf 192.168.1.50 # throughput both directions
    sudo python3 pi_cabletest.py --lldp 35            # identify switch/port via LLDP/CDP
    sudo python3 pi_cabletest.py --json > result.json
    sudo python3 pi_cabletest.py --tft                # also show progress/results on the 2.0" ST7789 TFT
    sudo python3 pi_cabletest.py --oled               # also show progress/results on the SSD1306 OLED
    python3 pi_cabletest.py --oled-demo               # print the OLED pages for a sample bad-cable run

Exit code: 0 = all pass, 1 = warnings, 2 = failures.

What it can and cannot tell you
  * Pi 3B built-in NIC is 10/100 only (pairs 1-2 and 3-6). A broken 4-5 / 7-8 pair
    will NOT show up on it. Use a USB gigabit adapter to exercise all four pairs.
  * Counters are measured as deltas over the test window, not lifetime totals.
  * No wiremap (opens/shorts/split pairs) without extra hardware. The PHY cable test
    uses the NIC's own TDR if the driver supports it (many USB NICs do not).
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

SYS = Path("/sys/class/net")
COL = {"PASS": "\033[32m", "WARN": "\033[33m", "FAIL": "\033[31m",
       "INFO": "\033[36m", "SKIP": "\033[90m"}
RANK = {"PASS": 0, "INFO": 0, "SKIP": 0, "WARN": 1, "FAIL": 2}
MODE_RE = re.compile(r"(\d+)base[^\s/]+/(Half|Full)")

ERR_STATS = ["rx_crc_errors", "rx_frame_errors", "rx_length_errors", "rx_errors",
             "tx_errors", "rx_dropped", "tx_dropped", "collisions",
             "rx_fifo_errors", "tx_carrier_errors", "rx_missed_errors"]
ETHTOOL_STAT_RE = re.compile(r"crc|err|coll|jabber|under|over|frag|align|drop|trunc|lost", re.I)


class Cancelled(Exception):
    """Raised inside a running suite when the caller sets the cancel event."""


# ---------------------------------------------------------------- helpers
def _reap(p):
    try:
        return p.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        p.kill()
        return p.communicate()


def run(cmd, timeout=30, cancel=None):
    """Run a command; returns (rc, stdout, stderr). rc 127 = missing, 124 = timeout.
    Polls `cancel` (a threading.Event) every 0.2 s and raises Cancelled if set."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} not found"
    t0 = time.time()
    while True:
        try:
            out, err = p.communicate(timeout=0.2)
            return p.returncode, out, err
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                p.terminate()
                _reap(p)
                raise Cancelled()
            if time.time() - t0 > timeout:
                p.terminate()
                out, err = _reap(p)
                return 124, out, "timeout"


def read_sys(iface, name):
    try:
        return (SYS / iface / name).read_text().strip()
    except OSError:
        return None


def to_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def max_speed(modes):
    return max((int(s) for s, _ in modes), default=0)


class Report:
    """Collects findings. Each item: {status, name, detail, section}.
    The server reads .items / .cur_section live from another thread."""

    def __init__(self, color=False, quiet=False):
        self.items, self.color, self.quiet = [], color, quiet
        self.cur_section = ""

    def section(self, title):
        self.cur_section = title
        if not self.quiet:
            print(f"\n== {title} ==")

    def add(self, status, name, detail=""):
        self.items.append({"status": status, "name": name, "detail": detail,
                           "section": self.cur_section})
        if self.quiet:
            return
        c, r = (COL[status], "\033[0m") if self.color else ("", "")
        lines = detail.splitlines() or [""]
        print(f"  {c}{status:<4}{r}  {name:<22} {lines[0]}")
        for extra in lines[1:]:
            print(f"        {'':<22} {extra}")

    def worst(self):
        return max((RANK[i["status"]] for i in self.items), default=0)


# ---------------------------------------------------------------- parsing
def parse_ethtool(iface):
    rc, out, _ = run(["ethtool", iface])
    d = {"ok": rc == 0, "speed": None, "duplex": None, "autoneg": None,
         "supported": [], "advertised": [], "partner": []}
    if rc != 0:
        return d
    keymap = {"Supported link modes": "supported",
              "Advertised link modes": "advertised",
              "Link partner advertised link modes": "partner"}
    key = None
    for line in out.splitlines():
        m = re.match(r"^\t([^\t:]+):\s*(.*)$", line)
        if m:
            k, v = m.group(1).strip(), m.group(2)
            key = keymap.get(k)
            if key:
                d[key] += MODE_RE.findall(v)
            elif k == "Speed":
                mm = re.match(r"(\d+)Mb/s", v)
                d["speed"] = int(mm.group(1)) if mm else None
            elif k == "Duplex":
                d["duplex"] = v.strip()
            elif k == "Auto-negotiation":
                d["autoneg"] = v.strip().lower()
        elif key and line.startswith("\t"):
            d[key] += MODE_RE.findall(line)
    return d


def read_stats(iface):
    return {n: to_int(read_sys(iface, f"statistics/{n}")) for n in ERR_STATS}


def read_ethtool_stats(iface):
    rc, out, _ = run(["ethtool", "-S", iface])
    stats = {}
    if rc == 0:
        for line in out.splitlines():
            m = re.match(r"^\s+([\w.\[\]-]+):\s+(\d+)$", line)
            if m and ETHTOOL_STAT_RE.search(m.group(1)):
                stats[m.group(1)] = int(m.group(2))
    return stats


def list_wired():
    """Physical, non-wireless interfaces (built-in NIC, USB Ethernet adapters)."""
    out = []
    try:
        for p in sorted(SYS.iterdir()):
            if p.name == "lo" or (p / "wireless").exists() or not (p / "device").exists():
                continue
            out.append(p.name)
    except OSError:
        pass
    return out


BUILTIN_DRIVERS = {"smsc95xx", "lan78xx", "bcmgenet"}   # Pi 3B / 3B+ / Pi 4-5 on-board NICs


def nic_driver(iface):
    try:
        return (SYS / iface / "device" / "driver").resolve().name
    except OSError:
        return ""


def usb_throughput_cap(iface):
    """A gigabit adapter on a USB 2.0 bus (Pi 3B) tops out near 300 Mb/s in practice."""
    try:
        bus = (SYS / iface / "device").resolve().parent / "speed"
        return 300 if int(bus.read_text().strip()) <= 480 else None
    except (OSError, ValueError):
        return None


def detect_iface():
    """Test port = an add-on adapter if present (built-in NIC stays free for management);
    among equals, prefer the one that has link."""
    cands = list_wired()
    cands.sort(key=lambda n: (nic_driver(n) in BUILTIN_DRIVERS, read_sys(n, "carrier") != "1"))
    return cands[0] if cands else None


def default_gateway(iface):
    rc, out, _ = run(["ip", "-4", "route", "show", "default", "dev", iface])
    m = re.search(r"default via (\S+)", out)
    return m.group(1) if m else None


def wait_for_gateway(iface, secs, cancel=None):
    """After link-up DHCP can take a few seconds; wait briefly for a default route."""
    t0 = time.time()
    while True:
        gw = default_gateway(iface)
        if gw or time.time() - t0 >= secs:
            return gw
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        time.sleep(0.5)


PAIR_NAMES = {"A": "1-2", "B": "3-6", "C": "4-5", "D": "7-8"}   # TDR letter -> RJ45 pins


def new_live():
    """Live telemetry shared with the dashboard; the suite updates it as it runs."""
    return {"link": None, "flaps": 0, "tdr": None,
            "ping": {"target": None, "sent": 0, "recv": 0, "loss": 0.0, "last": None,
                     "min": None, "avg": None, "max": None, "jitter": None},
            "errors": {"crc": 0, "other": 0}}


def link_details(iface):
    """Cheap snapshot of the link: carrier, speed, duplex, autoneg, both ends' best speed."""
    carrier = read_sys(iface, "carrier") == "1"
    et = parse_ethtool(iface)
    sysfs_speed = to_int(read_sys(iface, "speed"))
    return {"iface": iface, "carrier": carrier,
            "speed": (et["speed"] or (sysfs_speed if sysfs_speed > 0 else None)) if carrier else None,
            "duplex": (et["duplex"] or read_sys(iface, "duplex")) if carrier else None,
            "autoneg": et["autoneg"],
            "local_max": max_speed(et["supported"]),
            "partner_max": max_speed(et["partner"]) if carrier else 0,
            "driver": nic_driver(iface),
            "flaps_total": to_int(read_sys(iface, "carrier_changes"))}


def pair_status(link, tdr=None):
    """Per-pair health, pins 1-2 / 3-6 / 4-5 / 7-8.
    state: ok | suspect | bad | na (not exercised) | unknown (no link).
    Inferred from the negotiated speed; replaced by TDR results when the NIC provides them."""
    link = link or {}
    carrier = bool(link.get("carrier"))
    speed = link.get("speed") or 0
    lmax, pmax = link.get("local_max", 0), link.get("partner_max", 0)
    out = {}
    for name in PAIR_NAMES.values():
        gig_pair = name in ("4-5", "7-8")
        if not carrier:
            st, note = "unknown", "no link"
        elif not gig_pair:
            st, note = "ok", "link is up"
        elif speed >= 1000:
            st, note = "ok", "gigabit link"
        elif lmax >= 1000 and pmax >= 1000:
            st, note = "suspect", f"linked {speed or '?'}M, both ends gigabit"
        else:
            st, note = "na", "not exercised (10/100 link)"
        out[name] = {"state": st, "note": note, "length": None}
    for letter, d in (tdr or {}).items():
        name = PAIR_NAMES.get(letter)
        if name:
            ok = d["result"].upper() == "OK"
            out[name].update(state="ok" if ok else "bad",
                             note="TDR ok" if ok else "TDR: " + d["result"], length=d.get("length"))
    return out


def report_pairs(r, live):
    r.section("Pair summary")
    names = {"ok": "PASS", "suspect": "WARN", "bad": "FAIL", "na": "INFO", "unknown": "INFO"}
    for name, p in pair_status(live.get("link"), live.get("tdr")).items():
        length = f" ({p['length']:.1f} m)" if p.get("length") else ""
        r.add(names[p["state"]], f"pair {name}", p["note"] + length)


# ---------------------------------------------------------------- tests
def test_environment(r):
    r.section("Environment")
    missing = [t for t in ("ethtool", "ip", "ping") if not shutil.which(t)]
    for t in missing:
        r.add("FAIL", t, f"missing - sudo apt install {t}")
    if not missing:
        r.add("PASS", "required tools", "ethtool, ip, ping present")
    for t in ("iperf3", "tcpdump"):
        if not shutil.which(t):
            r.add("INFO", t, f"not installed (optional) - sudo apt install {t}")
    if os.geteuid() != 0:
        r.add("WARN", "privileges", "not root: PHY cable test, LLDP capture and auto link-up are unavailable")


def test_link(r, iface, root, live=None):
    """Returns None if there is no carrier, else negotiated speed in Mb/s (0 if unknown)."""
    r.section(f"Link ({iface})")
    carrier = read_sys(iface, "carrier")
    if carrier is None and root:
        run(["ip", "link", "set", iface, "up"])
        time.sleep(3)
        carrier = read_sys(iface, "carrier")
    if carrier != "1":
        r.add("FAIL", "carrier", "no link - unplugged, open/broken conductors, dead far-end port, or interface down")
        if live is not None:
            live["link"] = link_details(iface)
        return None

    et = parse_ethtool(iface)
    sysfs_speed = to_int(read_sys(iface, "speed"))
    speed = et["speed"] or (sysfs_speed if sysfs_speed > 0 else None)
    duplex = et["duplex"] or read_sys(iface, "duplex")
    r.add("PASS", "carrier", "link detected")
    r.add("INFO", "negotiated", f"{speed or '?'} Mb/s, {duplex or '?'} duplex, autoneg {et['autoneg'] or '?'}")

    rc, out, _ = run(["ip", "-4", "-br", "addr", "show", iface])
    if out.strip():
        r.add("INFO", "address", " ".join(out.split()[2:]) or "none")

    if et["autoneg"] == "off":
        r.add("WARN", "autoneg", "autonegotiation is OFF - forced speed/duplex is a common mismatch source")
    if duplex == "Half" and speed and speed >= 100:
        r.add("WARN", "duplex", "half duplex at 100M+ - likely duplex mismatch or bad autoneg")

    local_max = max_speed(et["supported"])
    partner_max = max_speed(et["partner"])
    if local_max and partner_max and speed:
        expected = min(local_max, partner_max)
        if speed < expected:
            r.add("WARN", "speed vs capability",
                  f"linked at {speed}M but both ends support {expected}M - suspect damaged/open pair "
                  f"(4-5, 7-8 for gigabit), Cat3-grade cable, or poor termination")
        else:
            r.add("PASS", "speed vs capability", f"linked at best common speed ({expected}M)")
    elif local_max and speed and not et["partner"]:
        r.add("INFO", "speed vs capability", "link partner capabilities not reported (fixed-speed partner?)")

    if local_max and local_max <= 100:
        r.add("INFO", "NIC limit", "this NIC is 10/100 only: pairs 4-5 and 7-8 are NOT exercised")
    if live is not None:
        live["link"] = link_details(iface)
    return speed or 0


def _stop_ping(proc, reader):
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    if reader:
        reader.join(2)


def soak(r, iface, target, duration, tick=None, cancel=None, live=None):
    live = live if live is not None else new_live()
    r.section(f"Soak test ({duration}s)")
    print(f"  running for ~{duration}s ...", file=sys.stderr)
    stats0, eth0 = read_stats(iface), read_ethtool_stats(iface)
    cc0 = to_int(read_sys(iface, "carrier_changes"))

    proc = reader = None
    lines, rtts = [], []
    if target and shutil.which("ping"):
        count = max(5, int(duration / 0.2))
        cmd = ["ping", "-I", iface, "-i", "0.2", "-W", "1", "-c", str(count), target]
        if shutil.which("stdbuf"):                       # line-buffer so replies arrive live
            cmd = ["stdbuf", "-oL"] + cmd
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        live["ping"] = dict(live["ping"], target=target)

        def read_ping():
            top = 0
            for line in proc.stdout:
                lines.append(line)
                m = re.search(r"icmp_seq=(\d+).*?time=([\d.]+) ms", line)
                if m:
                    top = max(top, int(m.group(1)))
                    t = float(m.group(2))
                    rtts.append(t)
                    n = len(rtts)
                    sent = max(top, n)
                    mean = sum(rtts) / n
                    var = max(0.0, sum(x * x for x in rtts) / n - mean * mean)
                    live["ping"] = {"target": target, "sent": sent, "recv": n,
                                    "loss": 100.0 * (sent - n) / sent, "last": t,
                                    "min": min(rtts), "avg": mean, "max": max(rtts),
                                    "jitter": var ** 0.5}

        reader = threading.Thread(target=read_ping, daemon=True)
        reader.start()

    t0, last, drops, next_stats = time.time(), read_sys(iface, "carrier"), 0, 0.0
    limit = duration + 2 if proc else duration
    while time.time() - t0 < limit:
        if cancel is not None and cancel.is_set():
            if proc:
                _stop_ping(proc, reader)
            raise Cancelled()
        c = read_sys(iface, "carrier")
        if c != last:
            drops += 1
            last = c
            live["flaps"] = drops
        # ping rc 2 = immediate error (no route/address): keep sampling the link anyway
        if proc and proc.poll() is not None and proc.returncode != 2:
            break
        now = time.time()
        if now >= next_stats:
            cur = read_stats(iface)
            d = {k: cur[k] - stats0[k] for k in cur}
            phys = d["rx_crc_errors"] + d["rx_frame_errors"] + d["rx_length_errors"]
            other = sum(v for k, v in d.items()
                        if v > 0 and k not in ("rx_crc_errors", "rx_frame_errors", "rx_length_errors"))
            live["errors"] = {"crc": phys, "other": other}
            next_stats = now + 1.0
        if tick:
            tick(min(1.0, (now - t0) / max(duration, 1)))
        time.sleep(0.1)

    out = ""
    if proc:
        _stop_ping(proc, reader)
        out = "".join(lines)

    # link stability
    cc1 = to_int(read_sys(iface, "carrier_changes"))
    changes = max(drops, cc1 - cc0)
    live["flaps"] = changes
    if changes:
        r.add("FAIL", "link stability", f"{changes} carrier change(s) - link dropped/flapped (loose RJ45, bad crimp, failing port)")
    else:
        r.add("PASS", "link stability", "no carrier changes")

    # ping
    if proc is None:
        r.add("SKIP", "ping", "no target (no default route on this interface; use a target)")
    else:
        m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received.*?([\d.]+)% packet loss", out)
        rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
        if not m:
            msg = out.strip().splitlines()
            r.add("FAIL", f"ping {target}", msg[-1] if msg else "no response")
        else:
            sent, rcvd, loss = int(m.group(1)), int(m.group(2)), float(m.group(3))
            detail = f"{rcvd}/{sent} replies, {loss:.1f}% loss"
            if rtt:
                mn, avg, mx, mdev = map(float, rtt.groups())
                detail += f", rtt min/avg/max {mn:.2f}/{avg:.2f}/{mx:.2f} ms, jitter {mdev:.2f} ms"
            status = "PASS"
            if loss > 2:
                status = "FAIL"
            elif loss > 0 or (rtt and float(rtt.group(4)) > 5):
                status = "WARN"
            r.add(status, f"ping {target}", detail)

    # counters (deltas)
    stats1, eth1 = read_stats(iface), read_ethtool_stats(iface)
    delta = {k: stats1[k] - stats0[k] for k in stats1}
    phys = delta["rx_crc_errors"] + delta["rx_frame_errors"] + delta["rx_length_errors"]
    if phys:
        r.add("FAIL" if phys >= 10 else "WARN", "PHY-level errors",
              f"{phys} CRC/frame/length errors in window - bad termination, damaged pair, EMI, or duplex mismatch")
    else:
        r.add("PASS", "PHY-level errors", "no CRC/frame/length errors")

    other = {k: v for k, v in delta.items()
             if v and k not in ("rx_crc_errors", "rx_frame_errors", "rx_length_errors")}
    if other:
        r.add("WARN", "other counters", ", ".join(f"{k}=+{v}" for k, v in other.items()))
    if delta["collisions"]:
        r.add("WARN", "collisions", "collisions on a switched link usually mean half duplex / mismatch")

    ed = {k: eth1[k] - eth0.get(k, 0) for k in eth1 if eth1[k] - eth0.get(k, 0) > 0}
    if ed:
        r.add("WARN", "ethtool -S deltas", ", ".join(f"{k}=+{v}" for k, v in sorted(ed.items())))


def test_iperf(r, server, link_speed, cancel=None, cap=None):
    r.section(f"Throughput (iperf3 -> {server})")
    if not shutil.which("iperf3"):
        r.add("SKIP", "iperf3", "not installed")
        return
    for reverse in (False, True):
        label = "download (-R)" if reverse else "upload"
        cmd = ["iperf3", "-c", server, "-t", "10", "-J"] + (["-R"] if reverse else [])
        # iperf3 servers briefly refuse a client that connects right after the previous test
        # ("unable to receive control message" / "busy"): retry those instead of failing the cable
        for attempt in range(3):
            rc, out, err = run(cmd, timeout=45, cancel=cancel)
            try:
                j = json.loads(out)
            except ValueError:
                j = None
            msg = (j or {}).get("error") or err.strip() or "no result"
            ok = bool(j) and "error" not in j and "end" in j
            transient = any(k in msg.lower() for k in ("control message", "busy", "refused", "reset"))
            if ok or not transient or attempt == 2:
                break
            for _ in range(15):                          # wait 1.5 s, still cancellable
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                time.sleep(0.1)
        if not ok:
            r.add("FAIL", label, msg)
            continue
        mbps = j["end"]["sum_received"]["bits_per_second"] / 1e6
        retr = j["end"].get("sum_sent", {}).get("retransmits")
        detail = f"{mbps:.1f} Mb/s" + (f", {retr} retransmits" if retr is not None and not reverse else "")
        status = "PASS"
        if link_speed:
            ref = min(link_speed, cap) if cap else link_speed
            pct = mbps / ref
            detail += f" ({pct * 100:.0f}% of {ref}M" + (" USB2 ceiling)" if ref != link_speed else " link)")
            status = "FAIL" if pct < 0.3 else "WARN" if pct < 0.6 else "PASS"
        if retr and retr > 50 and not reverse:
            status = max(status, "WARN", key=lambda s: RANK[s])
        r.add(status, label, detail)


def test_lldp(r, iface, seconds, root, cancel=None):
    r.section("Switch identification (LLDP/CDP)")
    if not (shutil.which("tcpdump") and root):
        r.add("SKIP", "lldp/cdp", "needs tcpdump and root")
        return
    print(f"  listening up to {seconds}s (LLDP ~30s, CDP ~60s intervals) ...", file=sys.stderr)
    flt = "ether proto 0x88cc or ether dst 01:00:0c:cc:cc:cc"
    rc, out, err = run(["tcpdump", "-l", "-i", iface, "-nn", "-v", "-s", "0", "-c", "1", flt],
                       timeout=seconds, cancel=cancel)
    keep = re.compile(r"(System Name|System Description|Port Description|Port-ID|Chassis ID|"
                      r"Device-ID|Platform|Native VLAN|VLAN|Management Address|Address)", re.I)
    lines = [l.strip() for l in out.splitlines() if keep.search(l)]
    if lines:
        r.add("INFO", "neighbor", "\n".join(lines[:12]))
    else:
        r.add("INFO", "neighbor", "no LLDP/CDP frame heard (switch may not send them)")


def test_phy_cable(r, iface, root, cancel=None, live=None):
    r.section("PHY cable diagnostics (TDR)")
    if not shutil.which("ethtool"):
        r.add("SKIP", "cable-test", "ethtool missing")
        return
    if not root:
        r.add("SKIP", "cable-test", "needs root")
        return
    rc, out, err = run(["ethtool", "--cable-test", iface], timeout=40, cancel=cancel)
    if rc != 0:
        first = (err.strip().splitlines() or ["unsupported"])[0]
        r.add("SKIP", "cable-test", f"not supported by this NIC/driver ({first})")
        return
    results = re.findall(r"Pair (\w), result:\s*(.+)", out)
    lengths = {p: float(v) for p, v in re.findall(r"Pair (\w), (?:fault )?length:\s*([\d.]+)\s*m", out)}
    if not results:
        r.add("INFO", "cable-test", out.strip() or "no data")
        return
    tdr = {pair: {"result": res.strip(), "length": lengths.get(pair)} for pair, res in results}
    if live is not None:
        live["tdr"] = tdr
    bad = False
    for pair, d in tdr.items():
        extra = f" ({d['length']:.1f} m)" if d["length"] is not None else ""
        ok = d["result"].upper() == "OK"
        bad |= not ok
        r.add("PASS" if ok else "FAIL", f"pair {pair}", d["result"] + extra)
    if not bad:
        r.add("PASS", "cable-test", "all pairs OK")


# ---------------------------------------------------------------- suite
def run_suite(r, iface, duration=20, target=None, iperf=None, lldp=0, cable_test=True,
              progress=None, cancel=None, live=None):
    """Run every enabled test, writing findings into Report `r`.

    progress(fraction 0..1) is called as the run advances.
    cancel is a threading.Event; set it to abort (raises Cancelled).
    """
    live = live if live is not None else new_live()
    root = os.geteuid() == 0
    duration = max(5, int(duration))
    W_LINK, W_IPERF, W_CABLE = 4.0, 22.0, 6.0
    total = W_LINK + duration + (W_IPERF if iperf else 0) + (lldp if lldp else 0) + (W_CABLE if cable_test else 0)
    done = 0.0

    def prog(frac=0.0, weight=0.0):
        if progress:
            progress(min(1.0, (done + weight * frac) / total))

    def chk():
        if cancel is not None and cancel.is_set():
            raise Cancelled()

    prog()
    test_environment(r)
    chk()
    speed = test_link(r, iface, root, live)
    done += W_LINK
    prog()
    chk()
    if speed is None:                       # no carrier: nothing more to test
        if progress:
            progress(1.0)
        return

    target = target or wait_for_gateway(iface, 12, cancel)
    if iperf == "auto":               # far-end Pi: its address is the DHCP gateway
        iperf = target
        if not iperf:
            r.section("Throughput")
            r.add("SKIP", "iperf3", "auto: no gateway / far-end Pi found on this port")
    soak(r, iface, target, duration, tick=lambda f: prog(f, duration), cancel=cancel, live=live)
    done += duration
    prog()
    chk()

    if iperf:
        test_iperf(r, iperf, speed, cancel, cap=usb_throughput_cap(iface))
        done += W_IPERF
        prog()
        chk()
    if lldp:
        test_lldp(r, iface, lldp, root, cancel)
        done += lldp
        prog()
        chk()
    if cable_test:
        test_phy_cable(r, iface, root, cancel, live)
        done += W_CABLE
    report_pairs(r, live)
    if progress:
        progress(1.0)


# ---------------------------------------------------------------- OLED
# SSD1306 128x32 I2C OLED, same geometry and paging as pi_sensors.py:
# 21 columns x 4 rows, a new page every 4 s. Pages: status/link, pairs, ping,
# errors/throughput, findings. Pin 1 = 3V3, 3 = SDA, 5 = SCL, 9 = GND (I2C bus 1, 0x3C).
# Enable I2C once: sudo raspi-config nonint do_i2c 0   Check: sudo i2cdetect -y 1 (look for 3c)
# If another program (e.g. pi_sensors.py) already drives the OLED, stop it first.
COLS = 21          # characters per line
ROWS = 4           # lines per page (8 px each on a 32 px display)
PAGE_SECONDS = 4
STATE_SHORT = {"ok": "OK", "suspect": "SUSP", "bad": "BAD", "na": "N/A", "unknown": "?"}
FONT_PATHS = ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "/usr/share/fonts/dejavu/DejaVuSansMono.ttf")


def _f(v, nd=1):
    return "-" if v is None else f"{v:.{nd}f}"


def compose_pages(s):
    """Dashboard snapshot (cabletester_server.Tester.snapshot) -> list of pages.
    Each page is a list of at most ROWS strings of at most COLS characters."""
    link = s.get("link") or {}
    pairs = s.get("pairs") or {}
    live = s.get("live") or {}
    ping = live.get("ping") or {}
    errs = live.get("errors") or {}
    rates = s.get("rates") or {}
    status = s.get("status")
    pages = []

    # ---- page 1: status / link / port / address
    if status == "running":
        head = f"RUNNING {int(s.get('progress', 0) * 100)}%"
    elif status == "done":
        head = f"RESULT: {s.get('verdict')}"
    elif status == "cancelled":
        head = "STOPPED"
    elif status == "error":
        head = "ERROR"
    else:
        head = "CABLE TESTER READY"
    if link.get("carrier"):
        duplex = {"Full": "FULL", "Half": "HALF"}.get(link.get("duplex"), "?")
        linkline = f"LINK {link.get('speed') or '?'}M {duplex}"
    else:
        linkline = "LINK: NONE"
    urls = s.get("urls") or []
    where = urls[0].replace("http://", "") if urls else (s.get("hostname") or "")
    pages.append([head, linkline, f"if:{link.get('iface') or '-'}", where])

    # ---- page 2: pairs
    def lab(n):
        p = pairs.get(n) or {"state": "unknown"}
        return f"{n} {STATE_SHORT.get(p['state'], '?')}"
    lens = [p["length"] for p in pairs.values() if p.get("length") is not None]
    pages.append(["PAIRS (RJ45 pins)",
                  f"{lab('1-2'):<10}{lab('3-6')}",
                  f"{lab('4-5'):<10}{lab('7-8')}",
                  f"len ~{max(lens):.0f}m" if lens else "len n/a (no TDR)"])

    # ---- pages 3-4: only once a run has started
    if s.get("run_id", 0) > 0:
        target = ping.get("target")
        if ping.get("recv"):
            pages.append([f"PING {target}" if target else "PING",
                          f"now {_f(ping['last'])} avg {_f(ping['avg'])}ms",
                          f"min{_f(ping['min'])} max{_f(ping['max'])} j{_f(ping['jitter'])}",
                          f"loss {ping['loss']:.1f}% {ping['recv']}/{ping['sent']}"])
        else:
            pages.append([f"PING {target}" if target else "PING", "no replies yet" if target else "no target", "", ""])
        pages.append(["ERRORS (this run)",
                      f"crc/frame: {errs.get('crc', 0)}",
                      f"other:{errs.get('other', 0)} drops:{live.get('flaps', 0)}",
                      f"RX {rates.get('rx', 0):.1f} TX {rates.get('tx', 0):.1f}Mb/s"])

    # ---- findings (FAIL first), three per page
    bad = [it for it in (s.get("items") or []) if it["status"] in ("FAIL", "WARN")]
    bad.sort(key=lambda it: it["status"] != "FAIL")
    n = (len(bad) + 2) // 3
    for i in range(n):
        chunk = bad[i * 3:(i + 1) * 3]
        pages.append([f"FINDINGS {i + 1}/{n}"] + [f"{it['status'][0]} {it['name']}" for it in chunk])

    return [[line[:COLS] for line in page[:ROWS]] for page in pages]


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
    def __init__(self, get_snapshot, address=0x3C, port=1, dry_run=False):
        super().__init__(daemon=True, name="oled")
        self.get_snapshot, self.address, self.port, self.dry = get_snapshot, address, port, dry_run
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
        except Exception as e:      # no I2C bus / no display wired yet
            if not self._warned:
                print(f"[oled] not available ({e}); will keep retrying quietly", file=sys.stderr, flush=True)
                self._warned = True
            return False

    def _draw(self, lines):
        if self.dry:
            print("[oled] | " + " | ".join(f"{l:<{COLS}}" for l in lines), file=sys.stderr, flush=True)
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
        page, flipped, last_key = 0, 0.0, None
        while not self._stop_evt.is_set():
            try:
                s = self.get_snapshot()
                pages = compose_pages(s)
                key = (s.get("status"), s.get("verdict"), s.get("run_id"))
                now = time.time()
                if key != last_key:
                    page, flipped, last_key = 0, now, key
                elif now - flipped >= PAGE_SECONDS:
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
    s = {"status": "running", "progress": 0.55, "verdict": None, "run_id": 1, "hostname": "cabletester",
         "urls": ["http://10.42.0.1:8080"],
         "link": {"iface": "enx00e04c680001", "carrier": True, "speed": 100, "duplex": "Full"},
         "pairs": {"1-2": {"state": "ok"}, "3-6": {"state": "ok"},
                   "4-5": {"state": "suspect"}, "7-8": {"state": "suspect"}},
         "live": {"ping": {"target": "192.168.77.1", "recv": 97, "sent": 100, "loss": 3.0,
                           "last": 0.8, "avg": 0.9, "min": 0.5, "max": 7.2, "jitter": 1.1},
                  "errors": {"crc": 4, "other": 0}, "flaps": 1},
         "rates": {"rx": 87.5, "tx": 2.1},
         "items": [{"status": "WARN", "name": "speed vs capability"}, {"status": "FAIL", "name": "link stability"},
                   {"status": "PASS", "name": "ping 192.168.77.1"}, {"status": "WARN", "name": "PHY-level errors"}]}
    for i, page in enumerate(compose_pages(s), 1):
        print(f"--- page {i} ---")
        for line in page:
            print(f"|{line:<{COLS}}|")


# ---------------------------------------------------------------- CLI
def _rate_tracker(iface):
    last = {}

    def get():
        rx = to_int(read_sys(iface, "statistics/rx_bytes"))
        tx = to_int(read_sys(iface, "statistics/tx_bytes"))
        now = time.time()
        out = {"rx": 0.0, "tx": 0.0}
        if last and now > last["t"]:
            dt = now - last["t"]
            out = {"rx": round(max(0, rx - last["rx"]) * 8 / dt / 1e6, 2),
                   "tx": round(max(0, tx - last["tx"]) * 8 / dt / 1e6, 2)}
        last.update(rx=rx, tx=tx, t=now)
        return out
    return get


def cli_snapshot_factory(iface, r, live, st):
    """Builds the same snapshot the web server builds, so the OLED pages are identical."""
    host, rates = socket.gethostname(), _rate_tracker(iface)

    def snap():
        link = link_details(iface)
        return {"status": st["status"], "progress": st["progress"], "verdict": st["verdict"],
                "run_id": 0 if st["status"] == "idle" else 1, "hostname": host, "urls": [],
                "link": link, "pairs": pair_status(link, live.get("tdr")),
                "live": {k: live.get(k) for k in ("ping", "errors", "flaps", "tdr")},
                "rates": rates(), "items": list(r.items)}
    return snap


def main():
    ap = argparse.ArgumentParser(description="Software-only Ethernet cable/link tester for Raspberry Pi")
    ap.add_argument("-i", "--iface", help="interface (default: auto-detect wired NIC)")
    ap.add_argument("-d", "--duration", type=int, default=20, help="soak seconds (default 20)")
    ap.add_argument("-t", "--target", help="ping target (default: default gateway)")
    ap.add_argument("--iperf", metavar="SERVER", help="run iperf3 against SERVER (both directions); 'auto' = the default gateway (far-end Pi)")
    ap.add_argument("--lldp", type=int, default=0, metavar="SEC", help="listen SEC seconds for LLDP/CDP")
    ap.add_argument("--no-cable-test", action="store_true", help="skip ethtool --cable-test (it bounces the link)")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--no-color", action="store_true")
    ap.add_argument("--tft", action="store_true", help="show progress and results on the ST7789 TFT (default pins)")
    ap.add_argument("--oled", action="store_true", help="show progress and results on the SSD1306 OLED")
    ap.add_argument("--oled-addr", default="0x3C", help="OLED I2C address (default 0x3C)")
    ap.add_argument("--oled-port", type=int, default=1, help="I2C bus number (default 1)")
    ap.add_argument("--hold", "--oled-hold", dest="hold", type=int, default=30, metavar="SEC",
                    help="keep the result on the display this long after the run (default 30, Ctrl-C to stop)")
    ap.add_argument("--oled-dry-run", action="store_true", help="print the OLED pages to stderr instead of driving I2C")
    ap.add_argument("--oled-demo", action="store_true", help="print every OLED page for a sample bad-cable run and exit")
    args = ap.parse_args()

    if args.oled_demo:
        oled_demo()
        return 0

    r = Report(color=sys.stdout.isatty() and not args.no_color, quiet=args.json)

    iface = args.iface or detect_iface()
    if not iface or not (SYS / iface).exists():
        print("No wired interface found. Use -i IFACE.", file=sys.stderr)
        return 2

    live = new_live()
    st = {"status": "idle", "progress": 0.0, "verdict": None}
    displays = []
    if args.tft:
        from tft_display import TftThread
        displays.append(TftThread(cli_snapshot_factory(iface, r, live, st)))
    if args.oled or args.oled_dry_run:
        displays.append(OledThread(cli_snapshot_factory(iface, r, live, st), address=int(args.oled_addr, 0),
                          port=args.oled_port, dry_run=args.oled_dry_run))
    for disp in displays:
        disp.start()

    st["status"] = "running"
    finished = True
    try:
        run_suite(r, iface, args.duration, args.target, args.iperf, args.lldp,
                  not args.no_cable_test, progress=lambda f: st.update(progress=f), live=live)
    except (Cancelled, KeyboardInterrupt):
        finished = False
        print("\ninterrupted", file=sys.stderr)

    worst = r.worst()
    verdict = {0: "PASS", 1: "WARN", 2: "FAIL"}[worst]
    st.update(status="done" if finished else "cancelled", verdict=verdict if finished else None)
    if args.json:
        print(json.dumps({"iface": iface, "verdict": verdict, "results": r.items}, indent=2))
    else:
        c, rs = (COL[verdict], "\033[0m") if r.color else ("", "")
        print(f"\nVERDICT: {c}{verdict}{rs}")

    if displays:
        try:
            time.sleep(max(0, args.hold))          # leave the result on the display
        except KeyboardInterrupt:
            pass
        for disp in displays:
            disp.stop()
            disp.join(3)
    return worst


if __name__ == "__main__":
    sys.exit(main())
