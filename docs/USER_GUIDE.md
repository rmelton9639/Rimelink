# RimeLink user guide

> This is the full guide. For the project overview see the [top-level README](../README.md). In the repo the tester software is in `software/tester/`, the far-end software in `software/farend/`, and the case in `hardware/case/`. Copy each software folder to its Pi and keep the files in each folder together.

A software-only Ethernet cable and link health tester for the Raspberry Pi, with a hardware start/stop button, a 2.0" color TFT, an HDMI display and a web dashboard you can run from a phone or tablet. A second "far-end" Pi lets you test a cable in the field with no router or switch.

![Wiring diagram](wiring.svg)

## What's in the box

| File | Runs on | Purpose |
|---|---|---|
| `pi_cabletest.py` | tester Pi | Test engine, OLED pages and command-line front end |
| `cabletester_server.py` | tester Pi | Web dashboard, GPIO button and display (imports the other two) |
| `tft_display.py` | tester Pi | 2.0" ST7789 TFT: screens, driver and test card |
| `install.sh` | tester Pi | Installs dependencies, the systemd service, HDMI kiosk, optional Wi-Fi hotspot |
| `farend_setup.sh` | far-end Pi | Makes the second Pi an iperf3 server and LLDP announcer; direct mode (also DHCP server) or switch mode |
| `farend_status.py` | far-end Pi | Status LED + OLED service: link, live and past iperf3 tests, LLDP neighbor and counters, errors |
| `wiring.svg` | - | Wiring diagram for both Pis |

The tester files (`pi_cabletest.py`, `cabletester_server.py`, `tft_display.py`, `install.sh`) live in `software/tester/` and go in one folder on the tester Pi. The far-end files (`farend_setup.sh`, `farend_status.py`) live in `software/farend/` and stay together on the far-end Pi.

## Hardware

**Tester Pi (Raspberry Pi 3B)**
- USB gigabit Ethernet adapter. This is the **test port**, and it exercises all four pairs.
- Built-in Ethernet (10/100). Free for management and SSH.
- Built-in Wi-Fi. Becomes the hotspot your phone or tablet joins.
- HDMI monitor (optional) and 1 momentary push button.
- 2.0" ST7789 240x320 SPI TFT (GMT020-02-6P). An SSD1306 128x32 I2C OLED works instead.

**Far-end Pi (optional, for field testing)**
- Any Pi with Ethernet and a USB power bank.
- Optional status LEDs, red on pin 16 and green on pin 18, each through 330 ohm. A green-only LED also works: just leave red off.
- Optional SSD1306 128x32 I2C OLED (0x3C).
- A Pi 4/5 (or a USB gigabit adapter on the far-end Pi) is needed for a full four-pair test. A Pi 3B's built-in port is 10/100 only, so the link negotiates 100M and pairs 4-5 and 7-8 are not exercised.

## Wiring (tester Pi)

Full drawing in `wiring.svg` (panel B). Pin numbers are physical header pins; the software uses BCM numbers.

| Part | Physical pin | BCM | Notes |
|---|---|---|---|
| Start/stop button | 36 and 34 | GPIO16 and GND | Button between the two pins. No resistor needed. |
| TFT VCC | 1 | 3V3 | **3.3 V only.** Never connect it to a 5 V pin. |
| TFT GND | 6 | GND | |
| TFT SCL | 23 | GPIO11 (SCLK) | SPI clock, despite the I2C-style name |
| TFT SDA | 19 | GPIO10 (MOSI) | SPI data |
| TFT RST | 11 | GPIO17 | |
| TFT DC | 22 | GPIO25 | |

This is for the 6-pin GMT020-02-6P, which has CS tied low on the board. On an 8-pin module, also wire CS to pin 24 (GPIO8) and BL to 3V3. Pin 1 is the end of the header nearest the SD card slot; check the board's pin-1 marking before wiring.

**Check the wiring** (stop the service first, because both use the pins):
```bash
sudo systemctl stop cabletester
sudo python3 tft_display.py --test            # color test card, Ctrl-C to finish
sudo python3 cabletester_server.py --led-test # reports button presses
sudo systemctl start cabletester
```

If the test card is wrong, add the matching option, then make it permanent by re-running the installer with it, for example `sudo bash install.sh -- --tft-flip`:

| The test card shows | Option |
|---|---|
| Nothing, or garbage | Check the wiring, then `--tft-spi-mode 0`, then `--tft-mhz 8` |
| White where it should be black | `--tft-no-invert` |
| Red and blue swapped | `--tft-bgr` |
| Upside down | `--tft-flip` |

### Earlier build: OLED and LEDs instead of the TFT

Install with:
```bash
sudo bash install.sh --oled -- --button-gpio 26 --green-gpio 22 --red-gpio 25
```
Button on pins 37 and 39, green LED on pin 15 and red on pin 22 (each through 330 ohm, common cathode to pin 20), OLED VCC pin 1, SDA pin 3, SCL pin 5, GND pin 9. Do not fit the red LED on pin 22 together with the TFT: that pin is the TFT's DC line. The server refuses to start if two functions share a pin.

## Wiring (far-end Pi)

Panel C of `wiring.svg`.

| Part | Physical pin | BCM | Notes |
|---|---|---|---|
| Red LED | 16 | GPIO23 | Through a 330 ohm resistor to the LED anode |
| Green LED | 18 | GPIO24 | Through a 330 ohm resistor to the LED anode |
| LED cathodes | 20 (or any GND) | GND | |
| OLED VCC / SDA / SCL / GND | 1 / 3 / 5 / 9 | 3V3 / GPIO2 / GPIO3 / GND | I2C bus 1, address 0x3C |

Common-anode bi-color LEDs will not work as drawn. For other pins, add `--red-gpio` and `--green-gpio` to the `ExecStart` line of `farend-status.service`.

## Setup

### Tester Pi

```bash
sudo bash install.sh              # service + HDMI kiosk
sudo bash install.sh --no-kiosk   # service only (headless)
sudo bash install.sh --oled       # SSD1306 OLED instead of the TFT
```

This installs `ethtool`, `iperf3`, `tcpdump`, `gpiozero`, the display driver and Chromium, enables SPI (reboot once if it was off), and creates a systemd service `cabletester` that starts at boot. The HDMI kiosk is written for Raspberry Pi OS Trixie (labwc). On older X11/LXDE images, add the same Chromium command to `~/.config/lxsession/LXDE-pi/autostart`.

Useful commands:
```bash
systemctl status cabletester
journalctl -u cabletester -f
```

### Wi-Fi hotspot (phone / tablet access)

Via the installer:
```bash
HOTSPOT_PASS=yourpassword sudo -E bash install.sh --hotspot
```
Or by hand. Stop the shop network from auto-connecting first, then create the hotspot:
```bash
nmcli connection show
sudo nmcli connection modify "ShopWiFi" connection.autoconnect no
sudo nmcli connection add type wifi ifname wlan0 con-name CableTester \
  autoconnect yes connection.autoconnect-priority 100 ssid CableTester \
  802-11-wireless.mode ap 802-11-wireless.band bg ipv4.method shared \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "yourpassword"
sudo nmcli connection up CableTester
```
Join the **CableTester** Wi-Fi and open `http://10.42.0.1:8080`.

- Do this from a keyboard or the built-in Ethernet port: it drops any SSH session running over Wi-Fi.
- To read the password back: `sudo nmcli -s -g 802-11-wireless-security.psk connection show CableTester`
- To change it: `sudo nmcli connection modify CableTester wifi-sec.psk "new-password"`, then `sudo nmcli connection up CableTester`.
- To undo: `sudo nmcli connection modify CableTester connection.autoconnect no`, then bring the shop connection back up.
- If the hotspot won't start, set the Wi-Fi country: `sudo raspi-config nonint do_wifi_country US`

### Far-end Pi

Two modes, depending on how the far-end Pi is plugged in:

```bash
sudo bash farend_setup.sh                 # DIRECT: cable under test runs from the tester straight to this Pi
sudo bash farend_setup.sh --lan           # SWITCH: this Pi sits on an existing network/switch, address by DHCP
sudo bash farend_setup.sh --lan --ip 192.168.1.50/24 --gw 192.168.1.1   # SWITCH with a fixed address
sudo bash farend_setup.sh eth1            # name another interface (any mode)
```

Both modes start an iperf3 server on port 5201, run LLDP every 5 seconds, and start the `farend-status` service that drives the LED and the OLED. `--no-led` and `--no-oled` leave either out. The script installs the OLED driver and tries to enable I2C; check with `sudo i2cdetect -y 1` (look for `3c`). Don't run the script over SSH on the port you're reconfiguring. Re-run it to switch modes.

- **DIRECT** gives the port `192.168.77.1/24` and **runs a DHCP server** for the tester's NIC. Never plug a far-end Pi in direct mode into a live network: it would answer DHCP requests for every device on it and conflict with the real router. The subnet is deliberately not NetworkManager's default `10.42.0.x`, which would collide with the tester's hotspot.
- **SWITCH** makes it an ordinary DHCP (or static) client. Use it when the cable under test goes to a switch or wall jack and the far-end Pi is on that same network.

## Using it

### Field routine
1. Power the far-end Pi first and let it boot.
2. Power the tester Pi.
3. Plug the cable under test between the two Pis (the tester's USB NIC to the far-end port). No crossover cable is needed.
4. Press the button, or tap **START TEST** on the dashboard.

On a wall jack or a live network, plug the USB NIC into the jack instead. The tester gets its address by DHCP and pings the gateway.

### Far-end Pi on a switch

Use this to test a run that ends at a switch port, with the far-end Pi plugged into the same switch or network:

1. Put the far-end Pi in switch mode: `sudo bash farend_setup.sh --lan` (it prints its address).
2. Plug the far-end Pi into any port on the switch.
3. Plug the cable under test between the tester's USB NIC and another port on the switch.
4. On the tester, set **iperf3 server** to the far-end Pi's address. `auto` won't work here, because the tester's gateway is the router. Set LLDP to about 35.

Notes:
- Only the cable from the tester to the switch is under test. The far-end Pi's own cable isn't.
- The tester's LLDP check hears the switch, not the far-end Pi, and reports the switch name and port. LLDP frames aren't forwarded.
- A Pi 3B far end only has a 10/100 port, so throughput through the switch tops out near 90 Mb/s. The tester judges throughput against its own link speed, so that can show a throughput WARN on a healthy cable. Use a Pi 4/5 (or a USB gigabit adapter) as the far end.

### TFT display

![TFT screens and test card](images/tft-screens.png)

One screen, refreshed about once a second, showing the same data as the dashboard:

- **Top band:** READY, TESTING with percent, PASS, WARN, FAIL or STOPPED, in color, with the link speed and duplex on the right. A progress bar runs under it during a test.
- **Pairs:** 1-2, 3-6, 4-5 and 7-8 as OK / SUSP / BAD / N/A.
- **Measurements:** ping, loss, errors and traffic. After a run with warnings or failures, this area alternates every 4 seconds with the list of findings, failures first.
- **Bottom line:** the dashboard address and the port under test.

`--display oled` or `--display none` changes or turns off the display. From the command line, `sudo python3 pi_cabletest.py --tft` shows a run on the TFT (default pins) and keeps the result up for 30 seconds (`--hold SEC`). `python3 tft_display.py --demo screens.png` draws every screen to a picture without hardware.

If a kernel overlay in `config.txt` already drives the panel (for a boot console), the software draws through that overlay's framebuffer instead of SPI. The rotation, color and speed settings then come from the overlay, except `--tft-flip`.

### LED meanings (only if you fit the optional LEDs)
| LED | Meaning |
|---|---|
| Green heartbeat | Ready |
| Green fast blink | Test running |
| Green solid | PASS |
| Green + red solid | WARN (amber on a bi-colour LED) |
| Red solid | FAIL |
| Red fast blink | Error (no wired interface, internal error) |

A short press starts a test; pressing during a run stops it.

### OLED display (with `--display oled`)

The OLED works like `pi_sensors.py`: 21 columns by 4 rows, a new page every 4 seconds, but the pages show the cable under test. It runs inside the same service, so it always matches the dashboard. The OLED code lives in `pi_cabletest.py`, so the command line can drive it too, with no web server: `sudo python3 pi_cabletest.py --oled` shows the run on the OLED and leaves the result on screen for 30 seconds (`--hold SEC` changes that). The state-change jump means that when a run starts or finishes the display returns to page 1.

| Page | Shows |
|---|---|
| 1 | READY, RUNNING 55% or RESULT: PASS / WARN / FAIL; link speed and duplex; test port; dashboard address |
| 2 | The four pairs (1-2, 3-6, 4-5, 7-8) as OK / SUSP / BAD / N/A, and cable length if the NIC can measure it |
| 3 | Ping: latest, average, min, max, jitter, and loss (after the first run starts) |
| 4 | CRC/frame errors, other counters, link drops, live RX/TX Mb/s (after the first run starts) |
| 5+ | WARN and FAIL findings, three per page (only when there are any) |

Setup: wire it as in "Earlier build" above, enable I2C once (`install.sh --oled` tries to: `sudo raspi-config nonint do_i2c 0`, reboot if it was off), and check it with `sudo i2cdetect -y 1`, which should show `3c`. Flags (server and command line): `--oled-addr` and `--oled-port` change the address and bus, and `--oled-dry-run` prints the pages to stderr instead of driving the display. `python3 pi_cabletest.py --oled-demo` prints every page for a sample bad-cable run and needs no hardware.

Two programs can't drive one OLED. If `pi_sensors.py` is running on this Pi, stop it first.

### Live parameter display (HDMI and dashboard)

The page shows the cable's parameters as tiles that update about once a second while a test runs (and between tests, for the link and throughput tiles). The HDMI kiosk uses the same page in a larger layout, `?display=1`, which hides the settings and shows only warnings and failures under the tiles.

| Tile | Shows |
|---|---|
| LINK | Negotiated speed and duplex, autoneg, the link partner's best speed, NIC driver |
| PAIRS | Health of pins 1-2, 3-6, 4-5 and 7-8: OK, SUSPECT, BAD, N/A (not exercised) or ? (no link) |
| LATENCY | Latest ping time, plus average, min, max and jitter |
| PACKET LOSS | Loss percentage and replies received / sent |
| CRC / FRAME ERRORS | Errors on the port during this run, other error counters, and link drops |
| LIVE THROUGHPUT | RX and TX Mb/s on the test port, with bars |
| CABLE LENGTH | From the PHY cable test, if the NIC supports it; otherwise n/a |

How the PAIRS tile decides:
- Pins 1-2 and 3-6 are OK whenever the link is up, because even a 10/100 link needs them.
- Pins 4-5 and 7-8 are OK at gigabit. If the link is only 100M although both ends can do gigabit, they show SUSPECT. If the other end is 10/100 only, they show N/A because that link doesn't use them.
- When the NIC supports the PHY cable test, its per-pair results replace the inference, and OPEN or SHORT shows as BAD with the length where the driver reports one.

### Far-end Pi status LED
| LED | Meaning |
|---|---|
| Red solid | Booted, but the iperf3 server isn't listening (yet, or it stopped) |
| Green solid | iperf3 server listening and Ethernet link up: ready for a test |
| Green slow blink | iperf3 listening, but no Ethernet cable connected |
| Green fast blink | A test is running right now |
| Off | Not powered, still booting, or the status service isn't running |

Green solid means the far end is ready: power it first, and wait for green before pressing the button on the tester. If you only wired a green LED, "off" is the not-serving state.

### Far-end Pi OLED

Same style as the tester's OLED (21 columns by 4 rows, a page every 4 seconds; `--page-seconds` changes that). It shows the far end's side of the test: what the iperf3 server reports and what LLDP sees. It runs inside the same `farend-status` service as the LED, so both always agree.

| Page | Shows |
|---|---|
| 1 | FAR-END READY / TEST RUNNING / FAR-END: NO CABLE / IPERF3 NOT SERVING; link speed and duplex; port and mode (DIRECT or LAN); this Pi's IP address |
| 2 | **iperf3 test.** Live: direction, seconds elapsed, rate now, average and bytes so far, and the client. Afterwards: the last test's direction, duration, average, min/max, retransmits and client (ABORT if it was cut short) |
| 3 | **iperf3 totals:** tests run, errors, data moved, best average rate |
| 4 | **LLDP neighbor:** system name, port, management IP and VLAN, or "none heard" |
| 5 | **LLDP counters:** frames sent and received, discarded, ageouts, neighbors seen and lost, and the neighbor's TTL |
| 6 | Link detail: speed, duplex and autoneg; the best speed each end supports; CRC errors this Pi's receiver saw since the link came up; link drops |
| 7 | CPU temperature, load, uptime, hostname |

While a test is running the display stays on page 2. When a test starts or ends it jumps to page 2 (the live view, then the summary), and goes back to page 1 when idle.

**UP and DOWN:** UP means the tester is uploading to this Pi (this Pi receives). DOWN means this Pi is sending to the tester, which is the `-R` half of a tester run. Retransmits are only reported for DOWN, because only the sending side counts them.

**Where the data comes from:** the iperf3 server's own text output, read from the journal of `iperf3-server.service` (`--iperf-unit` changes the unit, `--iperf-log PATH` reads a log file instead). `farend_setup.sh` starts the server with `--forceflush`, which is required: without it iperf3 holds its output back and the OLED sees results late or not at all. If you run iperf3 yourself, start it with `iperf3 -s --forceflush`. Parsing was checked against real iperf3 3.16 server output (upload, download and `-P 2`). LLDP comes from `lldpcli`, so lldpd has to be running (the setup script installs it).

**LLDP in direct mode:** the far-end Pi only hears an LLDP neighbor if the other end announces one. The tester Pi doesn't by default, so page 4 shows "none heard". To fix that, run `sudo apt install lldpd` on the tester Pi (nothing to configure). The far end then shows the tester's name, port and address, and the tester's own LLDP check keeps working. In switch mode the neighbor is the switch.

The CRC count on page 6 is useful on its own: it's what the far end received, so errors that only show in one direction of a marginal cable can show up here and not on the tester. The upload and download halves of one tester run count as separate iperf3 tests on page 3.

Preview without hardware: `python3 farend_status.py --oled-demo`, or `sudo python3 farend_status.py --dry-run` to print the LED states and OLED pages live. Other flags: `--oled-addr`, `--oled-port`, `--no-oled`, `--no-led`, `--no-iperf-watch`, `--no-lldp`.

### Dashboard settings
Open the **settings** section on the dashboard.

| Setting | Meaning |
|---|---|
| interface | Test port. Auto prefers the add-on USB adapter over the built-in NIC. |
| soak seconds | Length of the ping/error-counter test (default 20) |
| ping target | Blank = the default gateway |
| iperf3 server | Blank = skip. `auto` = the default gateway (the far-end Pi). Or an IP of any machine running `iperf3 -s`. |
| LLDP listen seconds | 0 = skip. About 10 with the far-end Pi, about 35 for a normal switch, about 65 to catch CDP. |
| PHY cable test | Uses the NIC's own cable diagnostics if the driver supports it. Bounces the link. |

The physical button reuses the last settings you started a run with.

### Command line
```bash
sudo python3 pi_cabletest.py                       # 20 s soak against the gateway
sudo python3 pi_cabletest.py -d 60 -t 192.168.1.1
sudo python3 pi_cabletest.py --iperf auto --lldp 10
sudo python3 pi_cabletest.py --json > result.json
sudo python3 pi_cabletest.py --tft                # also show the run on the TFT
sudo python3 pi_cabletest.py --oled               # also show the run on the SSD1306 OLED
```
Exit code: 0 = pass, 1 = warnings, 2 = failures.

## What it tests

| Test | Catches |
|---|---|
| Carrier / link | Unplugged, broken conductors, dead port |
| Pair summary | Per-pair view (1-2, 3-6, 4-5, 7-8) built from the speed negotiated and, where available, the PHY cable test |
| Speed vs capability | Linked below the best speed both ends support: a damaged pair, a poor termination, or Cat3-grade cable (needs a gigabit test port, and a gigabit far end) |
| Duplex / autoneg | Mismatch or forced settings |
| Link stability | Carrier drops and flaps during the soak |
| Ping loss and jitter | Intermittent faults |
| CRC, frame and length errors | Bad terminations, damaged pairs, EMI. Measured as deltas over the test window. |
| iperf3 throughput | Cables that pass light traffic but fail under load. Judged against a ~300 Mb/s ceiling when the adapter is on the Pi 3B's USB 2.0 bus. |
| LLDP / CDP | Which switch and port the cable lands on, and the VLAN |
| PHY cable test (TDR) | Opens, shorts and fault distance, if the driver supports it |

**Limits:** this is a link-health tester, not a certifier. It does not measure NEXT, return loss or category compliance, and without extra hardware it can't give a wiremap (opens, shorts, split pairs, miswires). Many Realtek USB adapters (r8152 driver) don't support the PHY cable test; check with `ethtool -i <iface>`. The step then shows SKIP and everything else still runs.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Dashboard won't load | Are you on the CableTester Wi-Fi? Try `http://10.42.0.1:8080`. Check `systemctl status cabletester`. |
| "no link" with a good cable | Far-end Pi not powered or not booted yet. Check the port LEDs. |
| Ping skipped ("no target") | No DHCP lease on the test port. Wait a few seconds after plugging in, or set a ping target. The tester waits up to 12 s. |
| Shop network misbehaves after plugging in the far-end Pi | It was left in DIRECT mode and is running a DHCP server. Unplug it, then run `sudo bash farend_setup.sh --lan`. |
| TFT blank | Does `/dev/spidev0.0` exist? If not: `sudo raspi-config nonint do_spi 0` and reboot. Check `journalctl -u cabletester` for `[tft]` lines, then run the test card (see Wiring). |
| TFT lit but wrong colors or upside down | See the test card table under Wiring. |
| Service stops with "pin used twice" | Two functions were given the same GPIO pin; the message names them. |
| OLED blank | Is I2C enabled and the display seen? `sudo i2cdetect -y 1` should list `3c`. Check `journalctl -u cabletester` for `[oled]` lines. Is `pi_sensors.py` still running? `luma.oled` missing: `sudo apt install python3-luma.oled` or `sudo pip3 install --break-system-packages luma.oled`. Preview without hardware: `--oled-dry-run`. |
| OLED text cut off or overlapping | Tell me your Pillow version (`python3 -c "import PIL; print(PIL.__version__)"`). The code switches font on newer versions, and the row spacing may need a tweak. |
| Far-end LED stays red | iperf3 isn't listening. On the far-end Pi: `systemctl status iperf3-server` and `journalctl -u iperf3-server`. |
| Far-end OLED says IPERF3 LOG not available | The status service couldn't read the iperf3 output: check `journalctl -u iperf3-server -n 20` works, that `iperf3-server.service` exists, or use `--iperf-log PATH`. |
| Far-end OLED says "no log lines yet" although tests ran | iperf3 isn't running with `--forceflush`. Re-run `sudo bash farend_setup.sh`, or start your own server with `iperf3 -s --forceflush`. |
| Far-end OLED says LLDP lldpd not available | `systemctl status lldpd`; install with `sudo apt install lldpd`. |
| Far-end OLED blank | `sudo i2cdetect -y 1` should list `3c`; check `journalctl -u farend-status` for `[oled]` lines; `luma.oled` missing: `sudo apt install python3-luma.oled` or `sudo pip3 install --break-system-packages luma.oled`. |
| Far-end shows NOT SERVING although iperf3 runs | The status service uses `ss` (package `iproute2`) to detect the listener. Check `systemctl status farend-status` for a warning. |
| Far-end LED off | Check `systemctl status farend-status`, the wiring, and that `farend_status.py` is still where `farend_setup.sh` was run from. Test with `sudo python3 farend_status.py --led-test`. |
| iperf3 FAIL | The far end isn't running `iperf3 -s`, or a firewall blocks TCP 5201. On the far-end Pi: `systemctl status iperf3-server`. |
| LLDP empty | Not necessarily a bad cable. Unmanaged switches and many managed ones don't send LLDP by default. |
| LED colours swapped | Use `--green-gpio` / `--red-gpio`, or swap the wires. Check with `--led-test`. |
| Button does nothing | Check the wiring with `--led-test`. It must connect GPIO16 (pin 36) to GND (pin 34). |
| SSH over the shop LAN drops when the far-end Pi is connected | The far-end DHCP gave the USB NIC a competing default route. On the tester: `sudo nmcli connection modify "Wired connection 2" ipv4.route-metric 600` (check the real profile name with `nmcli connection show`). |
| Not running as root | The PHY cable test, LLDP capture and automatic link-up need root. The service runs as root. |

## 3D-printed cases (RimeLink)

Files are in `hardware/case/` (the STLs are in `hardware/case/stl/`). The source is `rimelink_case.scad` (OpenSCAD, fully parametric); the STLs are print-ready exports. One body prints for **both** Pis; only the lid differs.

| File | Qty | Size (mm) | Notes |
|---|---|---|---|
| `rimelink_body.stl` | 2 | 171 x 113 x 36 | One per Pi. Floor down. |
| `rimelink_tester_lid.stl` | 1 | 171 x 113 x 5 | TFT window, START/STOP, POWER, RIMELINK |
| `rimelink_farend_lid.stl` | 1 | 171 x 113 x 5 | OLED window, OFF (red) / READY (green) LEDs, IPERF3 ON/OFF, RIMELINK |
| `rimelink_dock_joiner.stl` | 1 | 146 x 40 x 6 | Slides into the back of both bodies and locks them together |
| `rimelink_belt_hook.stl` | 1 | 50 x 54 x 40 | Printed on its side. Bolts to the joiner's tab |

Everything fits a 200 x 200 mm bed. Print in PLA or ABS at 0.2-0.3 mm layers, 3 or more perimeters, 20-30% infill, no supports. Print the belt hook in ABS or a tough filament if you can, because it carries the weight.

**Hardware:** 4 x M2.5 x 6 self-tapping screws per body (Pi), 7 x M3 x 10 self-tapping screws per lid, 4 x M3 x 10 with nuts (belt hook), 3 mm LEDs, a 5.5 x 2.1 mm panel-mount DC barrel jack, a small slide switch, a dual 18650 holder, a charge/boost PCB with a 5 V output, panel-mount push buttons (12 mm), and for the far end two 5 mm LEDs with resistors.

### Measure before you print

These are typical sizes, not your parts. Check each against the real part and change the value at the top of the `.scad` file: the USB NIC dongle (`nic_len`, `nic_w`, `nic_h`), the 18650 holder (`bat_l`, `bat_w`, `bat_h`), the charge PCB (`chg_x`, `chg_y`), the DC jack hole (`dc_d`), the switch (`sw_w`, `sw_h`), the push buttons (`btn_d`), the TFT module (`tft_pcb`, `tft_win`) and the OLED module (`oled_pcb`, `oled_win`). If the dovetail is too tight or loose, change `tc` (clearance per side) and re-export.

### What is on the case

- **Pi section:** only the built-in Ethernet jack, the SD card slot and the USB NIC's RJ45 are open. HDMI, audio, micro-USB power and the other USB ports are sealed.
- **Battery lane** (below the Pi): holds two 18650 cells in a holder and the charge PCB. A slot in the partition passes the wires to the Pi.
- **Charge end** (the end wall of the lane): round 5V DC IN jack, a red LED labelled CHARGING, a green LED labelled FULL, and a battery on/off slide switch labelled PWR (set `power_switch=false` to leave it out).
- **Lids:** every button and LED is engraved with its function. The tester has START/STOP and POWER. The far end has OFF (red), READY (green) and IPERF3 ON/OFF.
- **Battery safety:** use protected 18650 cells (or a charge board with protection), keep the cells the same make and charge level, and don't leave them charging unattended.

### Docking and belt hook

1. Put the two bodies back to back. The tester's lid faces one way, the far end's the other, and the floors touch.
2. Slide `rimelink_dock_joiner` into the grooves in the backs from the left end (the end without the connectors) until it stops. It's a tight sliding dovetail, like a camera plate.
3. Bolt `rimelink_belt_hook` to the joiner's tab that sticks out of the end. The belt goes between the stack and the hook's arm (gap for belts up to 12 mm, `belt_gap`). The pair hangs from the belt by its end. To separate them, slide the joiner out.

The joiner has no snap detent, because a detent would need supports to print. If it creeps in use, add a drop of glue or a piece of tape at the tab.

The trade name is a single variable, `brand`, at the top of the file.

## Security

The dashboard has no login, and the service runs as root. Anyone who can reach port 8080 can start a test. Keep it on the private hotspot or a trusted network. The dashboard rejects cross-site requests and validates the hostnames and numbers it passes to the system tools, but that is not a substitute for network isolation.

## Roadmap

- CSV report export of saved test results (planned)
- Wiremap add-on hardware for opens, shorts, split pairs and miswires
