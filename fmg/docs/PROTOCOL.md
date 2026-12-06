# FMG armband data protocol

The armband's ESP32-S3 sends the same frame over every link: USB, UART and Bluetooth LE.
A receiver needs one parser for all three.

## The frame (20 bytes, 200 per second)

| Byte | Field | Notes |
|---|---|---|
| 0–1 | `AA 55` | Sync |
| 2 | `seq` | Frame counter, `uint8`, wraps 255 → 0. A gap means frames were lost. |
| 3–18 | `ch1 … ch8` | 8 × `int16`, little-endian, millivolts at each sensor's divider node (0–3300) |
| 19 | CRC-8 | Polynomial `0x07`, init `0`, over bytes 2–18 (`seq` + payload) |

- A frame is taken every 5 ms (200 Hz).
- Each channel is the mean of 8 ADC reads.
- `chN` is the FSR on GPIO N.
- Higher mV means more force on that sensor. 0 mV means no force.

```python
def crc8(data):
    c = 0
    for v in data:
        c ^= v
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c

def parse(f):  # f: 20 bytes
    assert f[:2] == b"\xAA\x55" and crc8(f[2:19]) == f[19]
    seq = f[2]
    mv = [int.from_bytes(f[3 + 2 * i:5 + 2 * i], "little", signed=True) for i in range(8)]
    return seq, mv
```

## Bluetooth LE (wireless, default for the RDK X5)

| | |
|---|---|
| Device name (advertised) | `FMG-Band` |
| Service UUID | `7fa40001-fa32-4c6a-99b4-599d4fe322ef` |
| Frames characteristic | `7fa40002-fa32-4c6a-99b4-599d4fe322ef` (notify) |

- Bluetooth is **always on**, alongside the USB and UART modes. The board advertises
  until a client connects, and again after it disconnects.
- One client at a time.
- **Subscribe** to the frames characteristic to start the stream.
- Each notification carries **1 to 5 whole frames** back to back (20, 40, … 100 bytes).
  That's as many as fit in the link's ATT MTU, so at most 25 ms of data waits in the
  board. Split each notification every 20 bytes and check each frame's sync and CRC.
- The board asks for a 7.5–15 ms connection interval. Bluetooth adds roughly
  10–40 ms of delay. That's small next to the detector's own 0.2–0.4 s.
- The ESP32-S3 has Bluetooth **LE only** (no Classic). Use a BLE (GATT) client, not a serial port.

**Ready-made receivers:**
- `rdk/fmg_bridge.py`: on the RDK X5, USB first and Bluetooth when there is no USB; serves the detector page.
- `fmg/tools/fmg_ble_receiver.py`: minimal, prints rate, losses and the latest values.
- `fmg/tools/fmg_live.py --ble`: the detector page on a laptop, over Bluetooth.

## UART (wired, to the RDK X5 40-pin header)

- **Wiring:**
  - GPIO17 (TX) → RDK pin 10 (RX)
  - GPIO18 (RX) ← RDK pin 8 (TX)
  - GND ↔ GND
- **Settings:** 460800 baud, 8N1. On the RDK this is `/dev/ttyS1`.
- **Start the stream:** send the letter `b` once. The board then writes frames back to back.

## USB

- The native USB port appears as a serial port.
- Send `u`: binary frames on USB.
- Other letters, same on USB and UART:
  - `p`: plot text
  - `c`: CSV text
  - `s`: timing and Bluetooth stats

## What the receiver does next

- **Intent detection** runs in the browser, on `rdk/fmg_live.html`. It decides `rest` / `grip` / `release`
  every 50 ms and sends one glove command per attempt.
- **The glove link.** The page POSTs each command to the server that serves it:

  ```
  POST /api/intent   {"cmd": "grip"}  or  {"cmd": "release"}
  ```

  On the RDK X5, `rdk/fmg_bridge.py` (:8082) forwards it to the hand: servo exoskeleton (:8081) or pneumatic
  glove (:8080). On a laptop, `fmg/tools/fmg_live.py` only prints it.
