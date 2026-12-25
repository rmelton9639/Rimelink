#!/usr/bin/env python3
"""
tft_display.py - 2.0" ST7789 240x320 SPI colour TFT for the cable tester.

Keep this file next to pi_cabletest.py and cabletester_server.py. The server drives the
display by default; `pi_cabletest.py --tft` drives it from the command line.

Wiring (GMT020-02-6P, 3.3 V ONLY - never connect VCC to a 5 V pin):
    GND  pin 6          VCC  pin 1 (3V3)
    SCL  pin 23 GPIO11  SDA  pin 19 GPIO10     (this is SPI, not I2C, despite the names)
    RST  pin 11 GPIO17  DC   pin 22 GPIO25
    CS is tied low on the 6-pin module. On an 8-pin module wire CS to pin 24 (GPIO8 / CE0)
    and BL to 3V3.

Enable SPI once: sudo raspi-config nonint do_spi 0      Check: ls /dev/spidev0.0

    sudo python3 tft_display.py --test          # colour bars: check wiring, colours, orientation
    python3 tft_display.py --demo out.png       # draw the sample screens to PNG, no hardware

If a kernel driver already owns the panel (a boot-console overlay in config.txt), /dev/spidev0.0
does not exist. The screen is then drawn through that driver's framebuffer (/dev/fbN).
"""
import argparse
import sys
import threading
import time
from pathlib import Path

W, H = 320, 240                       # landscape
PIN_RST, PIN_DC = 17, 25              # BCM: physical 11, 22
SPI_HZ = 24_000_000
SPI_MODE = 3                          # clock idles high: what modules without a CS pin expect
VIEW_SECONDS = 4                      # measurements <-> findings, after a run with findings

BG, PANEL, LINE = (13, 17, 23), (22, 27, 34), (48, 56, 68)
TXT, DIM = (235, 239, 244), (150, 160, 172)
OK, WARN, FAIL, RUN = (63, 185, 80), (227, 179, 65), (248, 81, 73), (88, 166, 255)
PAIR_LOOK = {"ok": ("OK", OK), "suspect": ("SUSP", WARN), "bad": ("BAD", FAIL),
             "na": ("N/A", DIM), "unknown": ("?", DIM)}
FONT_DIRS = ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu")


# ---------------------------------------------------------------- drawing
_fonts = {}


def font(size, bold=False):
    from PIL import ImageFont
    key = (size, bold)
    if key not in _fonts:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        for d in FONT_DIRS:
            try:
                _fonts[key] = ImageFont.truetype(f"{d}/{name}", size)
                break
            except OSError:
                continue
        else:
            try:
                _fonts[key] = ImageFont.load_default(size)      # Pillow 10.1+
            except TypeError:
                _fonts[key] = ImageFont.load_default()
    return _fonts[key]


def fit(draw, text, fnt, width):
    """Shorten text with '..' until it fits."""
    text = str(text)
    if draw.textlength(text, font=fnt) <= width:
        return text
    while text and draw.textlength(text + "..", font=fnt) > width:
        text = text[:-1]
    return text + ".."


def _num(v):
    return "-" if v is None else f"{v:.1f}"


def headline(s):
    """(text, colour) for the top band."""
    st = s.get("status")
    if st == "running":
        return f"TESTING {int(s.get('progress', 0) * 100)}%", RUN
    if st == "done":
        v = s.get("verdict")
        return v or "DONE", {"PASS": OK, "WARN": WARN, "FAIL": FAIL}.get(v, DIM)
    if st == "cancelled":
        return "STOPPED", DIM
    if st == "error":
        return "ERROR", FAIL
    return "READY", OK


def findings(s):
    bad = [i for i in (s.get("items") or []) if i["status"] in ("FAIL", "WARN")]
    return sorted(bad, key=lambda i: i["status"] != "FAIL")


def render(s, show_findings=False):
    """Dashboard snapshot (cabletester_server.Tester.snapshot) -> 320x240 RGB image."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    link, live = s.get("link") or {}, s.get("live") or {}
    ping, errs, rates = live.get("ping") or {}, live.get("errors") or {}, s.get("rates") or {}

    # top band: state on the left, link on the right
    head, colour = headline(s)
    d.rectangle((0, 0, W, 47), fill=colour)
    d.text((10, 24), head, font=font(26, True), fill=BG, anchor="lm")
    if link.get("carrier"):
        speed, duplex = f"{link.get('speed') or '?'}M", f"{(link.get('duplex') or '?').upper()} DUPLEX"
    else:
        speed, duplex = "NO LINK", "check cable"
    d.text((W - 10, 16), speed, font=font(18, True), fill=BG, anchor="rm")
    d.text((W - 10, 35), duplex, font=font(12, True), fill=BG, anchor="rm")
    d.rectangle((0, 48, W, 52), fill=PANEL)
    if s.get("status") == "running":
        d.rectangle((0, 48, int(W * min(1, max(0, s.get("progress", 0)))), 52), fill=TXT)

    # the four pairs
    for i, name in enumerate(("1-2", "3-6", "4-5", "7-8")):
        label, col = PAIR_LOOK.get(((s.get("pairs") or {}).get(name) or {}).get("state"), PAIR_LOOK["unknown"])
        x = 6 + i * 78
        d.rectangle((x, 59, x + 73, 107), fill=PANEL, outline=col, width=2)
        d.text((x + 37, 72), name, font=font(14), fill=TXT, anchor="mm")
        d.text((x + 37, 92), label, font=font(18, True), fill=col, anchor="mm")

    bad = findings(s)
    if s.get("status") == "error":
        d.text((10, 124), "Test could not run:", font=font(15, True), fill=FAIL, anchor="lm")
        d.text((10, 146), fit(d, s.get("error") or "unknown error", font(14), W - 20),
               font=font(14), fill=TXT, anchor="lm")
    elif show_findings and bad:
        for i, it in enumerate(bad[:4]):
            y = 124 + i * 24
            col = FAIL if it["status"] == "FAIL" else WARN
            d.text((10, y), it["status"], font=font(14, True), fill=col, anchor="lm")
            name = it["name"]
            if i == 3 and len(bad) > 4:
                name = f"and {len(bad) - 3} more: see the dashboard"
                d.rectangle((8, y - 11, 66, y + 11), fill=BG)
            d.text((68, y), fit(d, name, font(15), W - 78), font=font(15), fill=TXT, anchor="lm")
    else:
        started = s.get("run_id", 0) > 0
        crc, other, drops = errs.get("crc", 0), errs.get("other", 0), live.get("flaps", 0)
        got = ping.get("recv")
        loss = ping.get("loss") or 0
        rows = [
            ("PING", f"{_num(ping.get('avg'))} ms" if got else "-",
             f"max {_num(ping.get('max'))}  jitter {_num(ping.get('jitter'))}" if got else "", TXT),
            ("LOSS", f"{loss:.1f}%" if started and ping.get("sent") else "-",
             f"{ping.get('recv', 0)} of {ping.get('sent', 0)}" if started and ping.get("sent") else "",
             FAIL if loss >= 5 else WARN if loss else TXT),
            ("ERRORS", str(crc + other) if started else "-",
             f"CRC {crc}   link drops {drops}" if started else "", WARN if crc or other or drops else TXT),
            ("TRAFFIC", f"{rates.get('rx', 0):.0f} Mb/s in", f"{rates.get('tx', 0):.0f} Mb/s out", TXT),
        ]
        for i, (label, value, note, col) in enumerate(rows):
            y = 124 + i * 24
            d.text((10, y), label, font=font(13), fill=DIM, anchor="lm")
            d.text((76, y), value, font=font(17, True), fill=col, anchor="lm")
            d.text((W - 10, y), note, font=font(13), fill=DIM, anchor="rm")

    # bottom line: where to find the dashboard, and the port under test
    d.line((0, 213, W, 213), fill=LINE)
    urls = s.get("urls") or []
    where = urls[0].replace("http://", "") if urls else (s.get("hostname") or "")
    d.text((10, 227), fit(d, where, font(14, True), 190), font=font(14, True), fill=RUN, anchor="lm")
    d.text((W - 10, 227), fit(d, link.get("iface") or "no port", font(12), 104), font=font(12), fill=DIM, anchor="rm")
    return img


def test_card():
    """Colour bars plus labels, for checking wiring, colour order and orientation."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    bars = (("RED", (255, 0, 0)), ("GREEN", (0, 255, 0)), ("BLUE", (0, 0, 255)), ("WHITE", (255, 255, 255)))
    for i, (name, col) in enumerate(bars):
        d.rectangle((i * 80, 40, i * 80 + 79, 150), fill=col)
        d.text((i * 80 + 40, 95), name, font=font(16, True), fill=(0, 0, 0) if name != "BLUE" else (255, 255, 255), anchor="mm")
    d.rectangle((0, 0, W - 1, H - 1), outline=(255, 255, 255))
    d.text((W // 2, 21), "TOP - TFT TEST", font=font(18, True), fill=(255, 255, 255), anchor="mm")
    d.text((W // 2, 176), "Names match their colours?", font=font(15), fill=(255, 255, 255), anchor="mm")
    d.text((W // 2, 204), "Background black, white edge on 4 sides?", font=font(13), fill=(255, 255, 255), anchor="mm")
    return img


def rgb565(img, little_endian=False):
    from PIL import Image, ImageChops
    r, g, b = img.split()
    hi = ImageChops.add(r.point([v & 0xF8 for v in range(256)]), g.point([v >> 5 for v in range(256)]))
    lo = ImageChops.add(g.point([(v & 0x1C) << 3 for v in range(256)]), b.point([v >> 3 for v in range(256)]))
    return Image.merge("LA", (lo, hi) if little_endian else (hi, lo)).tobytes()


# ---------------------------------------------------------------- hardware
class SpiPanel:
    def __init__(self, dc=PIN_DC, rst=PIN_RST, hz=SPI_HZ, mode=SPI_MODE, flip=False, invert=True, bgr=False):
        import spidev
        from gpiozero import OutputDevice
        self.dc = self.rst = None
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        try:
            self.spi.max_speed_hz, self.spi.mode = hz, mode
            self.dc, self.rst = OutputDevice(dc), OutputDevice(rst, initial_value=True)
            self.spi.writebytes([0])            # park the clock at its idle level before the reset
            for level, wait in ((1, 0.02), (0, 0.02), (1, 0.15)):
                self.rst.value = level
                time.sleep(wait)
            self._cmd(0x01)                     # software reset
            time.sleep(0.15)
            self._cmd(0x11)                     # sleep out
            time.sleep(0.12)
            self._cmd(0x3A, 0x55)               # 16 bits per pixel
            self._cmd(0x36, (0xA0 if flip else 0x60) | (0x08 if bgr else 0))     # landscape
            self._cmd(0x21 if invert else 0x20)
            self._cmd(0x13)                     # normal mode
            self.show(self._black())            # clear before switching on: no random pixels
            self._cmd(0x29)                     # display on
        except Exception:
            self._release()
            raise

    @staticmethod
    def _black():
        from PIL import Image
        return Image.new("RGB", (W, H))

    def _cmd(self, c, *data):
        self.dc.off()
        self.spi.writebytes([c])
        if data:
            self.dc.on()
            self.spi.writebytes(list(data))

    def show(self, img):
        self._cmd(0x2A, 0, 0, (W - 1) >> 8, (W - 1) & 0xFF)
        self._cmd(0x2B, 0, 0, (H - 1) >> 8, (H - 1) & 0xFF)
        self._cmd(0x2C)
        self.dc.on()
        self.spi.writebytes2(rgb565(img))

    def _release(self):
        for dev in (self.dc, self.rst):
            if dev:
                dev.close()
        self.spi.close()

    def close(self):
        try:
            self.show(self._black())
            self._cmd(0x28)
        finally:
            self._release()


class FbPanel:
    """The panel through a kernel framebuffer driver (fb_st7789v / panel-mipi-dbi)."""

    def __init__(self, fb, flip=False):
        sysfs = Path("/sys/class/graphics") / fb
        if (sysfs / "bits_per_pixel").read_text().strip() != "16":
            raise OSError(f"{fb} is not 16 bits per pixel")
        self.w, self.h = (int(v) for v in (sysfs / "virtual_size").read_text().split(","))
        self.stride = int((sysfs / "stride").read_text())
        self.path, self.flip = Path("/dev") / fb, flip

    def show(self, img):
        if self.flip:
            img = img.rotate(180)
        if self.h > self.w:
            img = img.rotate(90, expand=True)
        if img.size != (self.w, self.h):
            img = img.resize((self.w, self.h))
        raw, row = rgb565(img, little_endian=True), self.w * 2
        with open(self.path, "r+b", buffering=0) as f:
            for y in range(self.h):
                f.seek(y * self.stride)
                f.write(raw[y * row:(y + 1) * row])

    def close(self):
        self.show(SpiPanel._black())


def find_fb():
    for p in sorted(Path("/sys/class/graphics").glob("fb[0-9]*")):
        try:
            name = (p / "name").read_text().strip().lower()
        except OSError:
            continue
        if "st7789" in name or "mipi" in name:
            return p.name
    return None


def open_panel(**opts):
    """SPI if it is free, else a framebuffer driver that already owns the panel. Returns (panel, description)."""
    if not Path("/dev/spidev0.0").exists():
        fb = find_fb()
        if fb:
            return FbPanel(fb, opts.get("flip", False)), f"ST7789 through /dev/{fb}"
        raise OSError("/dev/spidev0.0 not found: sudo raspi-config nonint do_spi 0, then reboot")
    return SpiPanel(**opts), (f"ST7789 on SPI0 (DC GPIO{opts.get('dc', PIN_DC)}, RST GPIO{opts.get('rst', PIN_RST)}, "
                              f"mode {opts.get('mode', SPI_MODE)})")


class TftThread(threading.Thread):
    def __init__(self, get_snapshot, **opts):
        super().__init__(daemon=True, name="tft")
        self.get_snapshot, self.opts = get_snapshot, opts
        self.panel = None
        self._stop_evt = threading.Event()

    def _open(self):
        warned = False
        while not self._stop_evt.is_set():
            try:
                self.panel, what = open_panel(**self.opts)
                print(f"[tft] {what}", flush=True)
                return True
            except ImportError as e:
                print(f"[tft] {e} - display disabled (sudo apt install python3-spidev python3-pil "
                      "python3-gpiozero python3-lgpio)", file=sys.stderr, flush=True)
                return False
            except Exception as e:
                if not warned:
                    print(f"[tft] not available ({e}); will keep retrying quietly", file=sys.stderr, flush=True)
                    warned = True
                self._stop_evt.wait(30)
        return False

    def run(self):
        if not self._open():
            return
        last_key, since, shown = None, 0.0, None
        while not self._stop_evt.is_set():
            try:
                s = self.get_snapshot()
                key, now = (s.get("status"), s.get("run_id")), time.time()
                if key != last_key:
                    last_key, since = key, now
                view = s.get("status") == "done" and int((now - since) / VIEW_SECONDS) % 2 == 1
                img = render(s, view)
                raw = img.tobytes()
                if raw != shown:
                    self.panel.show(img)
                    shown = raw
            except Exception as e:                      # keep going after a hiccup
                print(f"[tft] {e}", file=sys.stderr, flush=True)
                shown = None
                self._stop_evt.wait(5)
            self._stop_evt.wait(1.0)
        try:
            self.panel.close()
        except Exception as e:
            print(f"[tft] {e}", file=sys.stderr, flush=True)

    def stop(self):
        self._stop_evt.set()


# ---------------------------------------------------------------- options shared by the programs
def add_args(ap):
    g = ap.add_argument_group("TFT display")
    g.add_argument("--tft-dc-gpio", type=int, default=PIN_DC, help="BCM pin (default 25 = physical 22)")
    g.add_argument("--tft-rst-gpio", type=int, default=PIN_RST, help="BCM pin (default 17 = physical 11)")
    g.add_argument("--tft-flip", action="store_true", help="turn the picture 180 degrees")
    g.add_argument("--tft-no-invert", action="store_true", help="use this if black shows as white")
    g.add_argument("--tft-bgr", action="store_true", help="use this if red and blue are swapped")
    g.add_argument("--tft-spi-mode", type=int, choices=(0, 3), default=SPI_MODE, help="try 0 if the screen stays blank (default 3)")
    g.add_argument("--tft-mhz", type=int, default=SPI_HZ // 1_000_000, help="SPI clock (default 24; lower it for long wires)")


def opts_from(args):
    return dict(dc=args.tft_dc_gpio, rst=args.tft_rst_gpio, hz=args.tft_mhz * 1_000_000, mode=args.tft_spi_mode,
                flip=args.tft_flip, invert=not args.tft_no_invert, bgr=args.tft_bgr)


def sample(status, verdict=None):
    good = verdict == "PASS" or status == "idle"
    pair = "ok" if good else "suspect"
    return {"status": status, "progress": 0.55, "verdict": verdict, "run_id": 0 if status == "idle" else 1,
            "hostname": "cabletester", "urls": ["http://10.42.0.1:8080"],
            "link": {"iface": "eth1", "carrier": True, "speed": 1000 if good else 100, "duplex": "Full"},
            "pairs": {"1-2": {"state": "ok"}, "3-6": {"state": "ok"}, "4-5": {"state": pair}, "7-8": {"state": pair}},
            "live": {} if status == "idle" else
            {"ping": {"recv": 100 if good else 97, "sent": 100, "loss": 0.0 if good else 3.0, "last": 0.8,
                      "avg": 0.9, "min": 0.5, "max": 1.4 if good else 7.2, "jitter": 0.2 if good else 1.1},
             "errors": {"crc": 0 if good else 4, "other": 0}, "flaps": 0 if good else 1},
            "rates": {"rx": 0, "tx": 0} if status != "running" else {"rx": 87.5, "tx": 2.1},
            "items": [] if good else [{"status": "WARN", "name": "speed vs capability"},
                                      {"status": "FAIL", "name": "link stability"},
                                      {"status": "WARN", "name": "PHY-level errors"}]}


def demo(path):
    from PIL import Image
    shots = [render(sample("idle")), render(sample("running")), render(sample("done", "PASS")),
             render(sample("done", "FAIL")), render(sample("done", "FAIL"), True), test_card()]
    sheet = Image.new("RGB", (W * 3 + 40, H * 2 + 30), (255, 255, 255))
    for i, im in enumerate(shots):
        sheet.paste(im, (10 + (i % 3) * (W + 10), 10 + (i // 3) * (H + 10)))
    sheet.save(path)
    print(f"wrote {path}")


def main():
    ap = argparse.ArgumentParser(description="Cable tester TFT: test card and sample screens")
    ap.add_argument("--test", action="store_true", help="show the colour test card until Ctrl-C")
    ap.add_argument("--demo", metavar="PNG", help="draw the sample screens to a PNG, no hardware needed")
    add_args(ap)
    args = ap.parse_args()
    if args.demo:
        demo(args.demo)
        return 0
    if not args.test:
        ap.print_help()
        return 1
    try:
        panel, what = open_panel(**opts_from(args))
    except Exception as e:
        print(f"TFT not available: {e}", file=sys.stderr)
        return 1
    print(f"{what}\nTest card is up. Ctrl-C to finish.\n"
          "  blank or garbage      check wiring, then try --tft-spi-mode 0, then --tft-mhz 8\n"
          "  black shows as white  --tft-no-invert\n"
          "  red and blue swapped  --tft-bgr\n"
          "  upside down           --tft-flip")
    try:
        panel.show(test_card())
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        panel.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
