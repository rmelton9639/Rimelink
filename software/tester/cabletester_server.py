#!/usr/bin/env python3
"""
cabletester_server.py - web dashboard + display + GPIO button for pi_cabletest.py

  * HTTP dashboard on port 8080 (phone / tablet / the Pi's own HDMI screen)
  * Push button starts / stops a test
  * 2.0" ST7789 colour TFT showing the cable under test (tft_display.py; see wiring.svg)
  * Optional instead of the TFT: SSD1306 128x32 I2C OLED (--display oled) and green / red LEDs

Keep this file next to pi_cabletest.py and tft_display.py. Run as root (PHY cable test, tcpdump, link-up).

    sudo python3 cabletester_server.py                 # normal
    sudo python3 cabletester_server.py --led-test      # check the button (and LEDs, if set)
    sudo python3 cabletester_server.py --no-gpio       # web only (testing on a laptop)

GPIO defaults (BCM numbering) - change with flags if your wiring differs:
    Button : BCM16 = physical pin 36, other leg to GND = physical pin 34
    TFT    : DC BCM25 = pin 22, RST BCM17 = pin 11, SCL pin 23, SDA pin 19, VCC pin 1, GND pin 6
    LEDs   : none (the TFT replaces them)
Earlier build (OLED + LEDs, button on pin 37):
    --display oled --button-gpio 26 --green-gpio 22 --red-gpio 25

LED meaning, if you fit them (series resistor 330R-1k per LED!)
    green heartbeat        idle / ready
    green fast blink       test running
    green solid            PASS
    green + red solid      WARN   (looks amber on a bi-colour LED)
    red solid              FAIL
    red fast blink         error (no wired interface / internal error)

HDMI: Chromium in kiosk mode shows http://localhost:8080/?display=1 (see install.sh).
Phone/tablet: browse to http://<pi-wifi-ip>:8080. The Pi's single Ethernet port is the
port UNDER TEST, so reach the dashboard over Wi-Fi (or a second USB NIC).

SECURITY: there is no login. Anyone who can reach the port can start a test. Keep it on
a private hotspot / trusted LAN.
"""
import argparse
import json
import os
import re
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pi_cabletest as ct  # noqa: E402
import tft_display as tft  # noqa: E402

try:
    from gpiozero import LED, Button
    HAVE_GPIO = True
except Exception:  # not installed / not a Pi
    HAVE_GPIO = False

HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-:]{0,252}$")  # no leading '-' (option injection)


# ---------------------------------------------------------------- GPIO
class Leds:
    def __init__(self, green, red, enabled=True):
        self.g = self.r = None
        if enabled and HAVE_GPIO:
            try:
                self.g = LED(green) if green >= 0 else None
                self.r = LED(red) if red >= 0 else None
            except Exception as e:
                print(f"[gpio] LED init failed: {e}", file=sys.stderr)
                self.g = self.r = None

    def set(self, mode):
        on = {"PASS": "g", "WARN": "gr", "FAIL": "r", "both": "gr"}.get(mode, "")
        blink = {"idle": ("g", 0.1, 1.9), "running": ("g", 0.25, 0.25), "error": ("r", 0.15, 0.15)}.get(mode)
        for name, led in (("g", self.g), ("r", self.r)):
            if not led:
                continue
            if name in on:
                led.on()
            elif blink and blink[0] == name:
                led.blink(on_time=blink[1], off_time=blink[2])
            else:
                led.off()


def led_test(args):
    if not HAVE_GPIO:
        print("gpiozero not installed: sudo apt install python3-gpiozero python3-lgpio")
        return 1
    leds = [(n, LED(p), p) for n, p in (("GREEN", args.green_gpio), ("RED", args.red_gpio)) if p >= 0]
    b = Button(args.button_gpio, pull_up=True, bounce_time=0.05)
    for name, led, pin in leds:
        print(f"{name} LED -> BCM{pin} ON for 2 s ...")
        led.on()
        time.sleep(2)
        led.off()
    if not leds:
        print("no LEDs configured (--green-gpio / --red-gpio); testing the button only")
    print(f"Button on BCM{args.button_gpio}: press it now (10 s) ...")
    t0, last = time.time(), None
    while time.time() - t0 < 10:
        if b.is_pressed != last:
            last = b.is_pressed
            print("  pressed" if last else "  released")
        time.sleep(0.02)
    print("done. LED wrong or dark: change --green-gpio / --red-gpio. Button dead: --button-gpio.")
    return 0


def pin_clashes(args):
    """GPIO pins given two jobs. Two outputs fighting over one pin looks like a dead display."""
    uses = []
    if not args.no_gpio:
        uses = [("button", args.button_gpio), ("green LED", args.green_gpio), ("red LED", args.red_gpio)]
    if args.display == "tft":
        uses += [("TFT DC", args.tft_dc_gpio), ("TFT RST", args.tft_rst_gpio),
                 ("TFT SPI", 10), ("TFT SPI", 11), ("TFT SPI", 8), ("TFT SPI", 9)]
    elif args.display == "oled" and args.oled_port == 1:
        uses += [("OLED I2C", 2), ("OLED I2C", 3)]
    seen = {}
    for name, pin in uses:
        if pin >= 0:
            seen.setdefault(pin, []).append(name)
    return [f"GPIO{p}: {' and '.join(n)}" for p, n in sorted(seen.items()) if len(n) > 1]


# ---------------------------------------------------------------- state machine
_link_cache = {"t": 0.0, "iface": None, "d": None}


def link_cached(iface):
    """ethtool-backed link details, refreshed at most every 2 s (the page polls faster)."""
    now = time.time()
    if now - _link_cache["t"] > 2 or _link_cache["iface"] != iface:
        _link_cache.update(t=now, iface=iface, d=ct.link_details(iface))
    return _link_cache["d"]


_url_cache = {"t": 0.0, "key": None, "urls": []}


def host_urls(port, exclude):
    now = time.time()
    if now - _url_cache["t"] > 5 or _url_cache["key"] != exclude:
        rc, out, _ = ct.run(["ip", "-4", "-br", "addr", "show"])
        urls = []
        for line in out.splitlines():
            p = line.split()
            if len(p) >= 3 and p[0] not in ("lo", exclude) and p[1] == "UP":
                urls += [f"http://{a.split('/')[0]}:{port}" for a in p[2:]]
        _url_cache.update(t=now, key=exclude, urls=urls)
    return _url_cache["urls"]


class Tester:
    def __init__(self, leds, defaults):
        self.gpio = False             # set by main() once the button works
        self.lock = threading.RLock()
        self.leds = leds
        self.params = dict(defaults)
        self.status = "idle"          # idle | running | done | cancelled | error
        self.verdict = None
        self.error = ""
        self.progress = 0.0
        self.report = None
        self.cur_iface = None
        self.started = self.finished = None
        self.cancel = threading.Event()
        self.run_id = 0
        self.history = []
        self.live = ct.new_live()
        self.rates = {"rx": 0.0, "tx": 0.0}
        threading.Thread(target=self._rate_loop, daemon=True).start()
        self.leds.set("idle")

    def _rate_loop(self):
        """Live RX/TX Mb/s on the port under test, from the kernel byte counters."""
        last = None
        while True:
            iface = self.cur_iface or self.params.get("iface") or ct.detect_iface()
            if iface:
                rx = ct.to_int(ct.read_sys(iface, "statistics/rx_bytes"))
                tx = ct.to_int(ct.read_sys(iface, "statistics/tx_bytes"))
                now = time.time()
                if last and last[0] == iface and now > last[3]:
                    dt = now - last[3]
                    self.rates = {"rx": round(max(0, rx - last[1]) * 8 / dt / 1e6, 2),
                                  "tx": round(max(0, tx - last[2]) * 8 / dt / 1e6, 2)}
                last = (iface, rx, tx, now)
            time.sleep(1)

    def start(self, overrides=None):
        with self.lock:
            if self.status == "running":
                return False, "already running"
            if overrides:
                self.params.update(overrides)
            iface = self.params.get("iface") or ct.detect_iface()
            if not iface:
                self.status, self.error, self.verdict = "error", "no wired interface found", None
                self.leds.set("error")
                return False, self.error
            self.cancel = threading.Event()
            self.report = ct.Report(color=False, quiet=True)
            self.live = ct.new_live()
            self.cur_iface, self.error, self.verdict = iface, "", None
            self.progress, self.finished, self.started = 0.0, None, time.time()
            self.status = "running"
            self.run_id += 1
            self.leds.set("running")
            threading.Thread(target=self._worker, daemon=True,
                             args=(iface, dict(self.params), self.cancel, self.report, self.run_id, self.live)).start()
            return True, "started"

    def stop(self):
        with self.lock:
            if self.status != "running":
                return False, "not running"
            self.cancel.set()
            return True, "stopping"

    def toggle(self):                      # physical button
        with self.lock:
            running = self.status == "running"
        return self.stop() if running else self.start()

    def _set_progress(self, f):
        self.progress = f

    def _worker(self, iface, p, cancel, rep, rid, live):
        outcome, err = "done", ""
        try:
            ct.run_suite(rep, iface, duration=p["duration"], target=p.get("target"),
                         iperf=p.get("iperf"), lldp=p.get("lldp", 0),
                         cable_test=p.get("cable_test", True),
                         progress=self._set_progress, cancel=cancel, live=live)
        except ct.Cancelled:
            outcome = "cancelled"
        except Exception as e:             # never let the worker die silently
            outcome, err = "error", repr(e)
            rep.add("FAIL", "internal error", err)
        with self.lock:
            self.finished = time.time()
            self.progress = 1.0 if outcome == "done" else self.progress
            self.status = outcome
            self.error = err
            if outcome == "done":
                self.verdict = {0: "PASS", 1: "WARN", 2: "FAIL"}[rep.worst()]
                self.leds.set(self.verdict)
            elif outcome == "cancelled":
                self.leds.set("idle")
            else:
                self.leds.set("error")
            self.history.insert(0, {"id": rid, "t": self.started, "iface": iface,
                                    "outcome": outcome, "verdict": self.verdict,
                                    "secs": round(self.finished - self.started, 1)})
            del self.history[20:]
        print(f"[run {rid}] {iface}: {outcome} {self.verdict or ''}", flush=True)

    def snapshot(self, port):
        with self.lock:
            rep = self.report
            items = list(rep.items) if rep else []
            counts = {"PASS": 0, "WARN": 0, "FAIL": 0}
            for it in items:
                if it["status"] in counts:
                    counts[it["status"]] += 1
            end = self.finished or time.time()
            snap = {
                "status": self.status, "verdict": self.verdict, "error": self.error,
                "progress": self.progress, "run_id": self.run_id,
                "section": rep.cur_section if rep else "",
                "elapsed": (end - self.started) if self.started else 0.0,
                "items": items, "counts": counts, "params": self.params,
                "history": self.history, "ifaces": ct.list_wired(),
                "hostname": socket.gethostname(), "gpio": self.gpio,
            }
            iface = self.cur_iface or self.params.get("iface") or ct.detect_iface()
        link = link_cached(iface) if iface else None
        snap["link"] = link
        snap["pairs"] = ct.pair_status(link, self.live.get("tdr"))
        snap["live"] = {k: self.live.get(k) for k in ("ping", "errors", "flaps", "tdr")}
        snap["rates"] = self.rates
        snap["urls"] = host_urls(port, iface)
        return snap


def clean_params(d):
    """Validate user-supplied settings (they end up in subprocess argv)."""
    out = {}
    if "duration" in d:
        out["duration"] = max(5, min(600, int(d["duration"])))
    if "lldp" in d:
        out["lldp"] = max(0, min(120, int(d["lldp"])))
    if "cable_test" in d:
        out["cable_test"] = bool(d["cable_test"])
    for k in ("target", "iperf"):
        if k in d:
            v = str(d[k] or "").strip()
            if v and not HOST_RE.match(v):
                raise ValueError(f"invalid {k}")
            out[k] = v or None
    if "iface" in d:
        v = str(d["iface"] or "").strip()
        if v and v not in ct.list_wired():
            raise ValueError("unknown interface")
        out["iface"] = v or None
    return out


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    tester = None
    port = 8080
    server_version = "CableTester/1.0"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, INDEX_HTML.encode(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(self.tester.snapshot(self.port))
        else:
            self._json({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        if self.headers.get("X-CT") != "1":          # blocks cross-site form posts
            return self._json({"ok": False, "error": "forbidden"}, 403)
        path = urlparse(self.path).path
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("bad body")
            if path == "/api/start":
                ok, msg = self.tester.start(clean_params(body))
            elif path == "/api/stop":
                ok, msg = self.tester.stop()
            else:
                return self._json({"ok": False, "error": "not found"}, 404)
        except (ValueError, TypeError) as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        self._json({"ok": ok, "error": None if ok else msg, "message": msg})


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Cable tester web dashboard + display + GPIO button")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--green-gpio", type=int, default=-1, help="BCM pin of a green status LED (default: none)")
    ap.add_argument("--red-gpio", type=int, default=-1, help="BCM pin of a red status LED (default: none)")
    ap.add_argument("--button-gpio", type=int, default=16, help="BCM pin (default 16 = physical 36, GND = pin 34)")
    ap.add_argument("--no-gpio", action="store_true")
    ap.add_argument("--display", choices=("tft", "oled", "none"), default="tft",
                    help="2.0\" ST7789 TFT (default), SSD1306 OLED, or none")
    tft.add_args(ap)
    ap.add_argument("--oled-addr", default="0x3C", help="OLED I2C address (default 0x3C)")
    ap.add_argument("--oled-port", type=int, default=1, help="I2C bus number (default 1)")
    ap.add_argument("--oled-dry-run", action="store_true", help="print the OLED pages to the log, drive no display")
    ap.add_argument("--led-test", action="store_true", help="light each LED (if set), report button presses, exit")
    ap.add_argument("-i", "--iface", help="default test interface (default: auto)")
    ap.add_argument("-d", "--duration", type=int, default=20)
    ap.add_argument("-t", "--target")
    ap.add_argument("--iperf", metavar="SERVER")
    ap.add_argument("--lldp", type=int, default=0)
    ap.add_argument("--no-cable-test", action="store_true")
    args = ap.parse_args()
    if args.oled_dry_run:
        args.display = "oled"
    clashes = pin_clashes(args)
    if clashes:
        ap.error("pin used twice - " + "; ".join(clashes))

    if args.led_test:
        return led_test(args)

    leds = Leds(args.green_gpio, args.red_gpio, enabled=not args.no_gpio)
    if leds.g or leds.r:                         # power-on lamp test
        leds.set("both")
        time.sleep(0.6)
    defaults = {"iface": args.iface, "duration": max(5, args.duration), "target": args.target,
                "iperf": args.iperf, "lldp": args.lldp, "cable_test": not args.no_cable_test}
    tester = Tester(leds, defaults)

    btn = None
    if not args.no_gpio and HAVE_GPIO:
        try:
            btn = Button(args.button_gpio, pull_up=True, bounce_time=0.05)
            btn.when_pressed = tester.toggle
            tester.gpio = True
        except Exception as e:
            print(f"[gpio] button init failed: {e}", file=sys.stderr)
    elif not args.no_gpio:
        print("[gpio] gpiozero missing - web only (sudo apt install python3-gpiozero python3-lgpio)", file=sys.stderr)

    display = None
    if args.display == "tft":
        display = tft.TftThread(lambda: tester.snapshot(args.port), **tft.opts_from(args))
    elif args.display == "oled":
        display = ct.OledThread(lambda: tester.snapshot(args.port),
                                address=int(args.oled_addr, 0), port=args.oled_port,
                                dry_run=args.oled_dry_run)
    if display:
        display.start()

    Handler.tester, Handler.port = tester, args.port
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"cable tester dashboard on http://{args.host}:{args.port}  (button BCM{args.button_gpio}, "
          f"display {args.display})", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))      # systemctl stop: blank the display on the way out
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        tester.stop()
        if display:
            display.stop()
            display.join(3)
        leds.set("off")
        httpd.server_close()
    return 0


INDEX_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cable Tester</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--line:#2a313c;--txt:#d7dde5;--dim:#8b949e;--amber:#e6a23c;--blue:#7fb4ff;
--pass:#3fb950;--warn:#e3b341;--fail:#f85149;--info:#58a6ff;--skip:#6e7681}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:15px/1.45 ui-monospace,"IBM Plex Mono",Menlo,Consolas,monospace}
header{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;justify-content:space-between;padding:.7rem 1rem;border-bottom:1px solid var(--line)}
h1{margin:0;font-size:1.05rem;letter-spacing:.14em;color:var(--amber)}
.badge{padding:.2rem .6rem;border:1px solid var(--line);border-radius:4px;font-size:.85rem;color:var(--dim)}
.badge.up{color:var(--pass);border-color:var(--pass)}.badge.down{color:var(--fail);border-color:var(--fail)}
main{max-width:980px;margin:0 auto;padding:1rem;display:grid;gap:1rem}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:1rem}
#banner{text-align:center;padding:1.4rem 1rem;border-width:2px}
#state{font-size:2.8rem;font-weight:700;letter-spacing:.12em}
#sub{color:var(--dim);min-height:1.4em}
.bar{height:10px;background:#0b0f14;border:1px solid var(--line);border-radius:5px;margin-top:.9rem;overflow:hidden}
#fill{height:100%;width:0;background:var(--blue);transition:width .4s}
.s-running{border-color:var(--blue)}.s-running #state{color:var(--blue)}
.s-PASS{border-color:var(--pass)}.s-PASS #state{color:var(--pass)}
.s-WARN{border-color:var(--warn)}.s-WARN #state{color:var(--warn)}
.s-FAIL,.s-error{border-color:var(--fail)}.s-FAIL #state,.s-error #state{color:var(--fail)}
.s-idle #state,.s-cancelled #state{color:var(--dim)}
button{font-family:inherit;cursor:pointer;border-radius:6px;border:1px solid var(--amber);background:#2a2110;color:var(--amber)}
button.big{width:100%;padding:1.1rem;font-size:1.25rem;font-weight:700;letter-spacing:.1em}
button.big.stop{border-color:var(--fail);background:#2a1214;color:var(--fail)}
#msg{color:var(--fail);min-height:1.2em;margin-top:.4rem;font-size:.85rem}
details summary{cursor:pointer;color:var(--dim);padding:.4rem 0}
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:.7rem;margin-top:.6rem}
label{display:grid;gap:.2rem;font-size:.8rem;color:var(--dim)}
input,select{background:#0b0f14;color:var(--txt);border:1px solid var(--line);border-radius:4px;padding:.5rem;font:inherit}
input[type=checkbox]{width:1.2rem;height:1.2rem;padding:0}
.sec{margin:.9rem 0 .3rem;color:var(--amber);font-size:.8rem;letter-spacing:.12em;text-transform:uppercase}
.row{display:grid;grid-template-columns:4.2rem 12rem 1fr;gap:.6rem;padding:.3rem 0;border-top:1px solid var(--line)}
.tag{font-weight:700}.t-PASS{color:var(--pass)}.t-WARN{color:var(--warn)}.t-FAIL{color:var(--fail)}.t-INFO{color:var(--info)}.t-SKIP{color:var(--skip)}
.dt{white-space:pre-wrap;word-break:break-word;color:var(--txt)}
.nm{color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:.85rem}td,th{padding:.25rem .4rem;text-align:left;border-top:1px solid var(--line)}th{color:var(--dim);font-weight:400}
footer{color:var(--dim);font-size:.8rem;padding:0 1rem 1.5rem;max-width:980px;margin:0 auto}
@media(max-width:640px){.row{grid-template-columns:3.6rem 1fr}.row .nm{grid-column:2}.row .dt{grid-column:1/-1}#state{font-size:2.1rem}}
body.display #state{font-size:3.4rem}body.display .ctl,body.display .hist{display:none}
body.display{font-size:20px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:.7rem}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:.75rem .9rem}
.tl{color:var(--dim);font-size:.72rem;letter-spacing:.14em}
.tv{font-size:1.6rem;font-weight:700;margin:.15rem 0}
.ts{color:var(--dim);font-size:.75rem;min-height:1.1em;word-break:break-word}
.tile.ok .tv{color:var(--pass)}.tile.warn .tv{color:var(--warn)}.tile.bad .tv{color:var(--fail)}.tile.na .tv{color:var(--dim)}
.tile.ok{border-color:#1f4a2b}.tile.warn{border-color:#5a4a14}.tile.bad{border-color:#6b1d1a}
#t-pairs{grid-column:span 2}
.pairs{display:grid;grid-template-columns:repeat(4,1fr);gap:.5rem;margin-top:.4rem}
.pair{border:2px solid var(--line);border-radius:6px;text-align:center;padding:.4rem .2rem}
.pn{font-weight:700}.pl{font-size:1.05rem;font-weight:700}.pt{font-size:.68rem;color:var(--dim);min-height:1em}
.p-ok{border-color:var(--pass)}.p-ok .pl{color:var(--pass)}
.p-suspect{border-color:var(--warn)}.p-suspect .pl{color:var(--warn)}
.p-bad{border-color:var(--fail)}.p-bad .pl{color:var(--fail)}
.p-na .pl,.p-unknown .pl{color:var(--dim)}
.mbar{height:6px;background:#0b0f14;border-radius:3px;margin-top:.3rem;overflow:hidden}
.mbar i{display:block;height:100%;width:0;background:var(--blue);transition:width .5s}
body.display #respanel,body.display .hist{display:none}
body:not(.display) #findpanel{display:none}
body.display .tv{font-size:2.3rem}
</style></head><body>
<header><h1>CABLE TESTER</h1><span id="host" class="badge"></span><span id="link" class="badge">link ?</span><span id="conn" class="badge">connecting</span></header>
<main>
<section id="banner" class="panel s-idle"><div id="state">READY</div><div id="sub"></div><div class="bar"><div id="fill"></div></div></section>
<section class="grid" id="tiles">
<div class="tile na" id="t-link"><div class="tl">LINK</div><div class="tv" id="v-link">-</div><div class="ts" id="s-link"></div></div>
<div class="tile" id="t-pairs"><div class="tl">PAIRS (RJ45 PINS)</div><div class="pairs" id="v-pairs"></div></div>
<div class="tile na" id="t-rtt"><div class="tl">LATENCY</div><div class="tv" id="v-rtt">-</div><div class="ts" id="s-rtt"></div></div>
<div class="tile na" id="t-loss"><div class="tl">PACKET LOSS</div><div class="tv" id="v-loss">-</div><div class="ts" id="s-loss"></div></div>
<div class="tile na" id="t-err"><div class="tl">CRC / FRAME ERRORS</div><div class="tv" id="v-err">-</div><div class="ts" id="s-err"></div></div>
<div class="tile na" id="t-rate"><div class="tl">LIVE THROUGHPUT</div><div class="tv" id="v-rate">-</div><div class="ts" id="s-rate"></div><div class="mbar"><i id="b-rx"></i></div><div class="mbar"><i id="b-tx"></i></div></div>
<div class="tile na" id="t-len"><div class="tl">CABLE LENGTH</div><div class="tv" id="v-len">-</div><div class="ts" id="s-len"></div></div>
</section>
<section class="panel ctl">
<button id="go" class="big">START TEST</button><div id="msg"></div>
<details><summary>settings</summary><div class="form">
<label>interface<select id="f-iface"></select></label>
<label>soak seconds<input id="f-dur" type="number" min="5" max="600"></label>
<label>ping target (blank = gateway)<input id="f-target" type="text" autocapitalize="off" autocorrect="off"></label>
<label>iperf3 server (blank = skip, auto = far-end Pi)<input id="f-iperf" type="text" autocapitalize="off" autocorrect="off"></label>
<label>LLDP listen seconds (0 = skip)<input id="f-lldp" type="number" min="0" max="120"></label>
<label>PHY cable test (bounces link)<input id="f-cable" type="checkbox"></label>
</div></details></section>
<section class="panel" id="findpanel"><div class="sec" style="margin-top:0">findings</div><div id="findings"></div></section>
<section class="panel" id="respanel"><div id="results"><div class="nm">No results yet. Press START or the hardware button.</div></div></section>
<section class="panel hist"><div class="sec" style="margin-top:0">recent runs</div><table id="hist"></table></section>
</main>
<footer id="foot"></footer>
<script>
const $=s=>document.querySelector(s);
if(new URLSearchParams(location.search).has('display'))document.body.classList.add('display');
let cur=null,formInit=false,lastKey='';
const get=async p=>(await fetch(p,{cache:'no-store'})).json();
const post=async(p,b)=>(await fetch(p,{method:'POST',headers:{'Content-Type':'application/json','X-CT':'1'},body:JSON.stringify(b||{})})).json();
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!==undefined)e.textContent=x;return e}
function params(){return{iface:$('#f-iface').value,duration:+$('#f-dur').value||20,target:$('#f-target').value,iperf:$('#f-iperf').value,lldp:+$('#f-lldp').value||0,cable_test:$('#f-cable').checked}}
$('#go').onclick=async()=>{
  try{const r=(cur&&cur.status==='running')?await post('/api/stop'):await post('/api/start',params());
  $('#msg').textContent=r.ok===false?(r.error||'failed'):'';}catch(e){$('#msg').textContent='request failed'}
};
function tile(id,cls,val,sub){const t=$('#t-'+id);t.className='tile '+cls;$('#v-'+id).textContent=val;const e=$('#s-'+id);if(e)e.textContent=sub||''}
const f1=x=>(x==null?'-':x.toFixed(1));
function renderTiles(s){
  const L=s.link||{},P=(s.live&&s.live.ping)||{},E=(s.live&&s.live.errors)||{},run=s.run_id>0;
  const pairs=Object.entries(s.pairs||{});
  if(!L.carrier)tile('link','bad','NO LINK','');
  else{
    const iffy=pairs.some(([n,p])=>p.state==='suspect'||p.state==='bad');
    tile('link',(L.duplex==='Half'||iffy)?'warn':'ok',(L.speed||'?')+'M '+(L.duplex||''),
      'autoneg '+(L.autoneg||'?')+' | partner '+(L.partner_max?L.partner_max+'M':'?')+' | '+(L.driver||''));
  }
  const pv=$('#v-pairs');pv.replaceChildren();
  pairs.forEach(([name,p])=>{
    const b=el('div','pair p-'+p.state);b.appendChild(el('div','pn',name));
    b.appendChild(el('div','pl',{ok:'OK',suspect:'SUSPECT',bad:'BAD',na:'N/A',unknown:'?'}[p.state]||'?'));
    b.appendChild(el('div','pt',p.length!=null?p.length.toFixed(0)+' m':p.note));pv.appendChild(b);
  });
  if(P.recv)tile('rtt',P.jitter>5?'warn':'ok',f1(P.last)+' ms','avg '+f1(P.avg)+' | min '+f1(P.min)+' | max '+f1(P.max)+' | jitter '+f1(P.jitter));
  else tile('rtt','na','-',run?(P.target?'waiting for replies':'no ping target'):'');
  if(P.sent)tile('loss',P.loss>2?'bad':P.loss>0?'warn':'ok',P.loss.toFixed(1)+'%',P.recv+' / '+P.sent+' replies');
  else tile('loss','na','-','');
  if(run)tile('err',E.crc>=10?'bad':E.crc>0?'warn':'ok',(E.crc||0)+' errors','other counters '+(E.other||0)+' | link drops '+((s.live&&s.live.flaps)||0));
  else tile('err','na','-','');
  const R=s.rates||{rx:0,tx:0},ref=L.speed||100;
  tile('rate',s.status==='running'||R.rx>1||R.tx>1?'ok':'na','RX '+f1(R.rx)+'  TX '+f1(R.tx),'Mb/s on '+(L.iface||'port'));
  $('#b-rx').style.width=Math.min(100,R.rx/ref*100)+'%';$('#b-tx').style.width=Math.min(100,R.tx/ref*100)+'%';
  const lens=pairs.map(([n,p])=>p.length).filter(x=>x!=null);
  if(lens.length)tile('len','ok',Math.max(...lens).toFixed(0)+' m','from PHY cable test (TDR)');
  else tile('len','na','n/a','needs a NIC with cable-test support');
}
function render(s){
  cur=s;
  let cls='s-'+s.status,txt='READY',sub='';
  if(s.status==='running'){txt='RUNNING';sub=s.section+' - '+Math.round(s.progress*100)+'%'}
  else if(s.status==='done'){txt=s.verdict;cls='s-'+s.verdict;sub=s.counts.FAIL+' fail, '+s.counts.WARN+' warn, '+s.counts.PASS+' pass - '+Math.round(s.elapsed)+'s'}
  else if(s.status==='cancelled'){txt='STOPPED';sub='partial results below'}
  else if(s.status==='error'){txt='ERROR';sub=s.error||''}
  $('#banner').className='panel '+cls;$('#state').textContent=txt;$('#sub').textContent=sub;
  $('#fill').style.width=(s.status==='running'?s.progress*100:(s.status==='done'?100:0))+'%';
  const L=s.link,lk=$('#link');
  if(L){lk.className='badge '+(L.carrier?'up':'down');lk.textContent=L.iface+': '+(L.carrier?('UP '+(L.speed||'?')+'M '+(L.duplex||'')):'NO LINK')}
  $('#host').textContent=s.hostname+(s.gpio?'':' (no gpio)');
  const c=$('#conn');c.className='badge up';c.textContent='online';
  const go=$('#go');go.textContent=s.status==='running'?'STOP TEST':'START TEST';go.classList.toggle('stop',s.status==='running');
  if(!formInit){
    const sel=$('#f-iface');sel.replaceChildren(new Option('auto',''));
    s.ifaces.forEach(i=>sel.add(new Option(i,i)));
    sel.value=s.params.iface||'';$('#f-dur').value=s.params.duration;$('#f-target').value=s.params.target||'';
    $('#f-iperf').value=s.params.iperf||'';$('#f-lldp').value=s.params.lldp||0;$('#f-cable').checked=!!s.params.cable_test;formInit=true;
  }
  const key=s.run_id+':'+s.items.length+':'+s.status;
  if(key!==lastKey){
    lastKey=key;const R=$('#results');R.replaceChildren();
    if(!s.items.length){R.appendChild(el('div','nm','No results yet. Press START or the hardware button.'))}
    let sec=null;
    s.items.forEach(it=>{
      if(it.section!==sec){sec=it.section;R.appendChild(el('div','sec',sec))}
      const r=el('div','row');r.appendChild(el('span','tag t-'+it.status,it.status));
      r.appendChild(el('span','nm',it.name));r.appendChild(el('span','dt',it.detail));R.appendChild(r);
    });
  }
  const F=$('#findings');F.replaceChildren();
  const iffy=s.items.filter(it=>it.status==='WARN'||it.status==='FAIL');
  if(!iffy.length)F.appendChild(el('div','nm',s.status==='done'?'No warnings or failures.':''));
  iffy.forEach(it=>{const r=el('div','row');r.appendChild(el('span','tag t-'+it.status,it.status));
    r.appendChild(el('span','nm',it.name));r.appendChild(el('span','dt',it.detail));F.appendChild(r)});
  renderTiles(s);
  const H=$('#hist');H.replaceChildren();
  s.history.slice(0,8).forEach(h=>{const tr=el('tr');
    [new Date(h.t*1000).toLocaleTimeString(),h.iface,h.verdict||h.outcome,h.secs+'s'].forEach(v=>tr.appendChild(el('td','',v)));H.appendChild(tr)});
  $('#foot').textContent=(s.urls.length?'Dashboard: '+s.urls.join('  '):'')+(s.gpio?'  |  Hardware button toggles start/stop.':'');
}
async function tick(){
  try{render(await get('/api/state'))}catch(e){const c=$('#conn');c.className='badge down';c.textContent='offline'}
  setTimeout(tick,700);
}
tick();
</script></body></html>
"""

if __name__ == "__main__":
    sys.exit(main())
