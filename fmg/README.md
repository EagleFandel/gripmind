# FMG armband

A forearm band with 8 force sensors (FSR402) that reads muscle bulge and tells whether the wearer is
**trying** to close or open the hand. It sends one glove command per attempt: `grip` or `release`.
Moved here from [dd2mf/ddc2026-fmg](https://github.com/dd2mf/ddc2026-fmg), which has the full history.

```
8 × FSR402 ──> ESP32-S3 (200 Hz, 8 ch, mV) ──USB / Bluetooth LE──> RDK X5 rdk/fmg_bridge.py (:8082)
                                                                     ├─ /live: detector page (browser)
                                                                     │     POST /api/intent {"cmd": "grip" | "release"}
                                                                     └─ forwards to servo :8081 / pneumatic :8080
```

| Path | What |
|---|---|
| `fmg/firmware/fmg_sampler/fmg_sampler.ino` | ESP32-S3 sampler: 8 × ADC1, 200 Hz, frames on USB, UART and Bluetooth LE (`FMG-Band`) |
| `fmg/docs/PROTOCOL.md` | The 20-byte frame, the Bluetooth UUIDs, and the glove link (`/api/intent`) |
| `rdk/fmg_live.html` | The user page (`:8082/live`): two tests, training, the glove command |
| `rdk/fmg_dev.html` | The dev page: every test (light, fingers still, arm moves...), live plots, link stats, recording with labels, training from any recording, re-zero, the detector's switches. It sits in the console (`:8083/console`, `panel.py`) under the servo and pump controls, and alone at `:8082/dev` |
| `fmg/tools/fmg_live.py` | Serves the same page on a laptop, with the band on USB or `--ble` (commands are only printed) |
| `fmg/tools/fmg_ble_receiver.py` | Minimal Bluetooth receiver: rate, losses, CSV |

## Hardware

Each channel is a voltage divider, FSR on GPIO1–8:

```
3V3 ── FSR ──┬── GPIOn        n = 1..8  (ADC1)
             └── 47 kΩ ── GND
```

- **The sensors.** All 8 FSRs share one 3V3 wire.
- **An FSR reads 0 mV until something presses it.** If the page says a sensor reads nothing, tighten the band there or put a hard bump (a coin, hot glue) behind it.
- **GPIO17 and GPIO18.** Keep them free: they are the wired UART to the RDK.

**Firmware.** Arduino IDE, board "ESP32S3 Dev Module", or `arduino-cli` with core `esp32:esp32` 4.x.

## Using the page

On the RDK: `http://<RDK>:8082/live`. On a laptop with the band on USB: `python fmg/tools/fmg_live.py`, then `http://localhost:8090`. The dev tools are in the console, `http://<RDK>:8083/console`, under the hand controls (or alone at `/dev`, also on the laptop).

**Language.** The page is in Chinese or English: the 中文 / EN switch at the top. The choice is kept in the browser; a first visit follows the browser's language.

**No numbers on this page.** It says only whether the detector is ready. The check counts (attempts caught, false commands, what was missed) are on the dev page.

**Keeping the detector.** After training, the page saves the detector in the browser and on the server (`fmg_detector.json` next to the server, not in git). A reload, another browser or the dev page gets it back, so the still test is only needed when the band goes back on. Have only one of them open while testing the hand: both send every glove command. The dev page has a switch to stop its own.

1. **Still test** (about 45 s), every time the band goes on.
   - Arm resting on the table: rest, then 3 fists and 3 open hands, as far as you can.
   - When it ends, the detector trains.
   - The page says whether the detector is ready, or to run the test again.
2. **Moving test** (about 2 min), after the still test.
   - With the hand relaxed: turn the palm, bend the wrist, lift the arm, bend the elbow.
   - Then a fist and an open hand palm down, palm up and with the arm raised, and while turning the palm.
   - When it ends, these moves are added to the detector.

Both tests are full effort. A weak hand still tries to close and open all the way, so the detector learns that.

**The glove command.**
- It shows large on the page and goes to `/api/intent`.
- It latches: relaxing does not open the glove. Only an attempt to open does.
- After a command, the next one waits for 300 ms of rest.

**Recordings.** Every test is saved as a CSV in `recordings/` next to the server, so it can be replayed.

## How the detector works

- **Model.** LDA (shrinkage 0.1).
- **Features.**
  - How hard each sensor is pressed: the mean of the last 100 ms.
  - How fast that is changing: against the 100 ms from 200 ms earlier. The change shows an attempt starting, before the hand gets there.
- **Training.** Moves are learned from 0.1 s after the muscles start.
- **Decisions.** Every 50 ms.
  - Close fires on the first update.
  - Open needs 100 ms at ≥ 80%, because turning the palm looks like an open hand.
- **No pause during arm moves.** Commands fire whatever the arm is doing. The dev page has a switch that holds them while the reading is far from everything trained; it is off by default.
- **Results.**
  - One healthy tester, held-out repeats from 5 still tests, 6–7 Dec 2026: 20 of 27 attempts caught.
    - 6/6 on the two wearings where the band sat well.
    - 2/6 where it fit badly.
  - The fit matters more than anything else.
  - Retrain every wearing: a detector from an earlier wearing gets 20–40% right.
