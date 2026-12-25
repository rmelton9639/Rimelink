# RimeLink

A Raspberry Pi **network cable and link tester** with a matching **far-end unit**, built for field work: a battery-powered, belt-wearable pair of 3D-printed boxes that test a cable run without needing a router or switch.

![RimeLink case lids](docs/images/case-lids.png)

## What it does

**Tester Pi** (`software/tester/`)

- Link speed, duplex and autonegotiation, and what both ends support
- Per-pair health for pins 1-2, 3-6, 4-5 and 7-8 (inferred from the negotiated speed, or measured when the NIC has a PHY cable test)
- Ping soak: loss, latency and jitter, plus link drops and CRC / frame error deltas
- iperf3 throughput both ways, LLDP / CDP neighbor, PHY cable test (TDR) where the NIC supports it
- A web dashboard for a phone or tablet (Wi-Fi hotspot), an HDMI kiosk view, a start/stop button, and an SSD1306 OLED with paged results

**Far-end Pi** (`software/farend/`)

- iperf3 server and LLDP announcer, started at boot
- Status LED and an OLED showing live and past iperf3 tests (read from the server's own output), the LLDP neighbor and counters, link detail and CRC errors seen by its receiver
- Direct mode (cable runs straight between the two Pis) or switch mode (far end sits on an existing network)

**Hardware** (`hardware/case/`)

- Parametric OpenSCAD case: one body for both Pis, a lid for each, two 18650 cells with a charge board, a 5 V barrel charge jack with CHARGING / FULL LEDs, and a battery switch
- Sliding dovetail dock that locks the two cases back-to-back, and a belt hook for a tool belt or regular belt

## Status

An early working prototype. Be clear about what is verified:

- **Software:** works on the author's hardware (Raspberry Pi 3B, USB gigabit NIC). The parsers were checked against real iperf3 and lldpd output.
- **Case v2:** checked in CAD only (valid solids, fits a 200 x 200 mm bed, sections inspected). It has **not** been printed or fit-tested. The dongle, battery holder, charge board, jack, buttons and display sizes in the `.scad` are typical-part guesses marked `(MEASURE)`.

### Known gaps

- The tester software drives the **SSD1306 OLED**; the latest tester hardware uses a **2.0" ST7789 TFT**, and software support for it is not written yet.
- The software's default GPIO pins do not match the latest wiring. Tester start/stop button: use `--button-gpio 16` (physical pin 36). Far-end LEDs on pins 16 (red) and 18 (green) need `--red-gpio 23 --green-gpio 24`, which you add to the `ExecStart` line of `farend-status.service`.
- The far-end button has no function yet (the case labels it IPERF3 ON/OFF).
- `docs/wiring.svg` predates the TFT, the batteries and the latest far-end pins.

See [ROADMAP.md](ROADMAP.md) for what is planned.

## Repository layout

```
software/tester/   pi_cabletest.py, cabletester_server.py, install.sh
software/farend/   farend_status.py, farend_setup.sh
hardware/case/     rimelink_case.scad, build.sh, stl/ (print-ready), previews/
docs/              USER_GUIDE.md (full guide), BOM.md, wiring.svg
```

## Quick start

Tester Pi:

```bash
cd software/tester
sudo bash install.sh                 # dependencies, service, HDMI kiosk
sudo python3 pi_cabletest.py         # or run a one-off test from the command line
```

Far-end Pi:

```bash
cd software/farend
sudo bash farend_setup.sh            # direct mode; add --lan when it sits on a switch
```

Case (needs OpenSCAD 2021.01 or newer):

```bash
bash hardware/case/build.sh          # regenerates every STL into hardware/case/stl/
```

The [user guide](docs/USER_GUIDE.md) covers wiring, the hotspot, the OLED pages, the field routine and troubleshooting. The parts list is in [docs/BOM.md](docs/BOM.md).

## Licenses

Code is under the [MIT License](LICENSE). Hardware design files and documentation (`hardware/`, `docs/`) are under [CC BY-SA 4.0](LICENSE-HARDWARE.txt).

"RimeLink" is a working name. A quick search found no network-tool product with that name, but that is not a trademark clearance.

## Contributing

Ideas and bugs are welcome as issues (templates are provided). The ROADMAP has an "Ideas inbox" for things that are not yet planned.
