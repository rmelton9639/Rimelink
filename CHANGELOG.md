# Changelog

## 0.2.0 - TFT display and current pin defaults

Tester
- New `tft_display.py`: 2.0" ST7789 TFT (240x320, SPI) with verdict, link, pairs, live measurements and findings. Works over SPI, or through the kernel framebuffer if an overlay already owns the panel. `--test` shows a color test card
- **Changed default:** the display is now the TFT. Use `--display oled` (or `install.sh --oled`) for the SSD1306. `--no-oled` is replaced by `--display none`
- **Changed default:** start/stop button is GPIO16 (physical pin 36, GND pin 34); was GPIO26 (pin 37)
- **Changed default:** no status LEDs; the TFT replaces them. The old red LED pin (GPIO25) is now the TFT's DC line
- The server refuses to start if two functions share a GPIO pin
- `install.sh` passes anything after `--` to the server

Far end
- **Changed default:** red LED is GPIO23 (pin 16) and green LED is GPIO24 (pin 18); were GPIO25 (pin 22) and GPIO22 (pin 15)

Docs
- Wiring diagram redrawn, with a panel for each Pi

To keep the earlier wiring: tester `--display oled --button-gpio 26 --green-gpio 22 --red-gpio 25`, far end `--green-gpio 22 --red-gpio 25`.

## 0.1.0 - initial repository

Tester (`software/tester/`)
- Link, ping-soak, error-counter, iperf3, LLDP/CDP and PHY cable-test checks with a PASS / WARN / FAIL verdict
- Per-pair health summary (1-2, 3-6, 4-5, 7-8)
- Web dashboard with live parameter tiles, HDMI kiosk view, GPIO start/stop button, status LEDs
- SSD1306 OLED pages (`--oled`), also from the command line
- iperf3 retry for the brief "server busy" window between back-to-back runs
- Prefers a USB gigabit adapter over the built-in NIC as the test port

Far end (`software/farend/`)
- iperf3 server (`--forceflush`) and lldpd announcer, direct and switch modes
- Status LED and OLED: live and past iperf3 tests parsed from the server output, LLDP neighbor and counters, link detail, system page

Hardware (`hardware/case/`)
- One parametric case body for both Pis, tester and far-end lids, 2 x 18650 + charge board lane, charge jack with CHARGING / FULL LEDs and battery switch
- Sliding dovetail dock joiner and belt hook
- Case v2 is CAD-checked only; not yet printed or fit-tested
