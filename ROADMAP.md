# Roadmap

## Next up

- [ ] **CSV report export** of saved test results (and a printable report for customer jobs)
- [ ] **Pair-health test**: limit the USB NIC to 100 Mb/s to check pins 1, 2, 3, 6, then restore gigabit to check 4, 5, 7, 8; show the result on the dashboard and display
- [ ] **Far-end button**: toggle the iperf3 server on and off (matches the IPERF3 ON/OFF label on the lid)
- [ ] **Check the TFT on a real panel** (GMT020-02-6P): run `tft_display.py --test`, and change the defaults if it needs any `--tft-` option
- [ ] **Tester power button** that shuts the Pi down. Check before wiring the power button to pin 3: the only pin that wakes a halted Pi is GPIO3 (physical pin 5), so confirm the wake behavior on a real Pi 3B
- [ ] **One config file for GPIO pins** (tester and far end). The tester installer already accepts options after `--`; the far end does not
- [ ] **Add the batteries and charge board to `docs/wiring.svg`**
- [ ] **Fit-test case v2**: print, measure the real parts, update the `(MEASURE)` values in `rimelink_case.scad`

## Suggested during the design review (not committed to)

- [ ] A snap detent on the dovetail joiner (needs a printable design, because a bump on the lower tongue would need supports)
- [ ] A separate battery door in the lid so cells can be swapped without removing the lid
- [ ] Wiremap add-on hardware for opens, shorts, split pairs and miswires
- [ ] LLDP on the tester (`sudo apt install lldpd`) so the far end shows the tester as its neighbor in direct mode

## Ideas inbox

Add new ideas here as they come up, then move the good ones above.

-

## Done

- **0.2.0**: tester TFT display, pin defaults matched to the latest wiring, new wiring diagram.
- **0.1.0**: tester software, far-end software, OLED displays, dock and belt hook, case v2 (CAD-checked). See [CHANGELOG.md](CHANGELOG.md).
