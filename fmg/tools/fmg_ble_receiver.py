#!/usr/bin/env python3
"""Minimal Bluetooth LE receiver for the FMG armband (docs/PROTOCOL.md).

Connects to the board advertising as "FMG-Band", subscribes to its frames and calls
on_frame(seq, mv) for each one: 200 per second, mv = 8 sensor readings in millivolts.
Every second it prints the rate, lost and bad frames, and the latest readings.

    pip install bleak
    python fmg_ble_receiver.py              # or: --name FMG-Band --csv out.csv

Linux (RDK X5) uses BlueZ: Bluetooth must be on (bluetoothctl power on).
"""
import argparse
import asyncio
import time

from bleak import BleakClient, BleakScanner

FRAMES_UUID = "7fa40002-fa32-4c6a-99b4-599d4fe322ef"
FRAME = 20


def crc8(data):
    c = 0
    for v in data:
        c ^= v
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


class Receiver:
    def __init__(self, csv_path=None):
        self.n = self.lost = self.bad = 0
        self.last_seq, self.mv = None, [0] * 8
        self.csv = open(csv_path, "w") if csv_path else None
        if self.csv:
            self.csv.write("t_s,seq," + ",".join(f"ch{i}" for i in range(1, 9)) + "\n")
        self.t0 = time.time()

    def feed(self, data):
        """One notification: 1-5 whole frames back to back."""
        for k in range(0, len(data) - FRAME + 1, FRAME):
            f = bytes(data[k:k + FRAME])
            if f[:2] != b"\xAA\x55" or crc8(f[2:19]) != f[19]:
                self.bad += 1
                continue
            seq = f[2]
            mv = [int.from_bytes(f[3 + 2 * i:5 + 2 * i], "little", signed=True) for i in range(8)]
            if self.last_seq is not None:
                self.lost += ((seq - self.last_seq) & 0xFF) - 1
            self.last_seq = seq
            self.on_frame(seq, mv)

    def on_frame(self, seq, mv):
        """Put your own processing here (detector, glove command, ...)."""
        self.n += 1
        self.mv = mv
        if self.csv:
            self.csv.write(f"{time.time() - self.t0:.4f},{seq}," + ",".join(map(str, mv)) + "\n")


async def main(name, csv_path):
    rx = Receiver(csv_path)
    while True:
        print(f"Looking for {name}...", flush=True)
        dev = await BleakScanner.find_device_by_name(name, timeout=10)
        if not dev:
            continue
        gone = asyncio.Event()
        try:
            async with BleakClient(dev, disconnected_callback=lambda _: gone.set()) as c:
                await c.start_notify(FRAMES_UUID, lambda _, d: rx.feed(d))
                print(f"Connected to {name} ({dev.address})", flush=True)
                rx.last_seq, n0, t0 = None, rx.n, time.time()
                while not gone.is_set():
                    await asyncio.sleep(1)
                    now = time.time()
                    print(f"{(rx.n - n0) / (now - t0):6.1f} frames/s  lost {rx.lost}  bad {rx.bad}  mV {rx.mv}", flush=True)
                    n0, t0 = rx.n, now
        except Exception as e:
            print(f"Bluetooth: {e}", flush=True)
        print("Disconnected; retrying.", flush=True)
        await asyncio.sleep(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="FMG-Band", help="advertised name of the armband (default FMG-Band)")
    ap.add_argument("--csv", help="also write every frame to this CSV file")
    a = ap.parse_args()
    try:
        asyncio.run(main(a.name, a.csv))
    except KeyboardInterrupt:
        pass
