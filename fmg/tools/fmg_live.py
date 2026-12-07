#!/usr/bin/env python3
"""FMG live view for a laptop: reads the ESP32's 20-byte frames over USB or Bluetooth and serves
the detector page (rdk/fmg_live.html, the same page the RDK bridge serves at :8082/live).
On the RDK, run rdk/fmg_bridge.py instead: it also forwards the glove commands to the hand.

Run it on the computer the ESP32 is plugged into (needs pyserial):
    python fmg_live.py                       # finds the port itself
    python fmg_live.py --port /dev/cu.usbmodemXXXX --http 8090
Or over Bluetooth LE, from any computer in range (needs bleak):
    python fmg_live.py --ble                 # connects to the board advertising as "FMG-Band"
Then open http://localhost:8090 (or http://<this-computer's-IP>:8090 from the same network).

It switches the firmware to USB binary mode ('u'), so it parses exactly the frames the
RDK X5 will get: AA 55 | seq | 8 x int16 LE mV | CRC-8 (poly 0x07) over seq+payload.
This script owns the serial port: stop it before using the Arduino serial monitor or esptool.
"""
import argparse
import collections
import glob
import itertools
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import serial
except ImportError:  # only needed for USB; --ble works without it
    serial = None

HERE = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.path.join(HERE, "recordings")
DET_FILE = os.path.join(HERE, "fmg_detector.json")  # the pages' trained detector, so a reload or another browser keeps it
PAGE = os.path.join(HERE, "..", "..", "rdk", "fmg_live.html")  # the same pages the RDK bridge serves at /live
DEV_PAGE = os.path.join(HERE, "..", "..", "rdk", "fmg_dev.html")  # and /dev
SYNC, FRAME, KEEP = b"\xAA\x55", 20, 200 * 120  # keep two minutes in memory
BLE_NAME = "FMG-Band"
BLE_FRAMES = "7fa40002-fa32-4c6a-99b4-599d4fe322ef"  # notify: whole 20-byte frames, up to 5 per notification
LABELS = ("rest", "grip", "release", "other")


def crc8(data):
    c = 0
    for v in data:
        c ^= v
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


class Link:
    def __init__(self, port, pins):
        self.want_port, self.pins = port, pins
        self.lock = threading.Lock()
        self.buf = collections.deque(maxlen=KEEP)
        self.times = collections.deque(maxlen=400)
        self.total = self.crc_err = self.dropped = 0
        self.last_seq, self.ser, self.port = None, None, None
        self.connected, self.error, self.stats_line = False, "", ""
        self.rec, self.label = None, "rest"
        threading.Thread(target=self.run, daemon=True).start()

    def find_port(self):
        if self.want_port:
            return self.want_port
        pats = ["/dev/cu.usbmodem*", "/dev/cu.usbserial*", "/dev/cu.wchusbserial*", "/dev/ttyACM*", "/dev/ttyUSB*"]
        found = sorted(p for pat in pats for p in glob.glob(pat))
        return found[0] if found else None

    def run(self):
        while True:
            p = self.find_port()
            if not p:
                self.connected, self.error = False, "No ESP32 serial port found. Plug it in."
                time.sleep(1)
                continue
            try:
                s = serial.Serial()
                s.port, s.baudrate, s.timeout = p, 115200, 0.05
                s.dtr = s.rts = False  # don't pulse the auto-reset lines
                s.open()
                time.sleep(0.2)
                s.write(b"u")
                s.reset_input_buffer()
                self.ser, self.port, self.connected, self.error, self.last_seq = s, p, True, "", None
                self.read_loop(s)
            except (serial.SerialException, OSError) as e:
                self.error = str(e)
            self.connected, self.ser = False, None
            time.sleep(1)

    def read_loop(self, s):
        data, text, aligned, last_poke = bytearray(), bytearray(), False, time.time()
        while True:
            chunk = s.read(512)
            data += chunk
            if not chunk and time.time() - last_poke > 2:  # board reset or in another mode
                s.write(b"u")
                last_poke = time.time()
            while True:
                i = data.find(SYNC)
                if i < 0:
                    keep = 1 if data.endswith(b"\xAA") else 0
                    text += data[: len(data) - keep]
                    del data[: len(data) - keep]
                    break
                if i:
                    text += data[:i]
                    del data[:i]
                    aligned = False
                if len(data) < FRAME:
                    break
                f = bytes(data[:FRAME])
                if crc8(f[2:19]) != f[19]:
                    if aligned:  # a frame where one was due, with a bad checksum
                        self.crc_err += 1
                    aligned = False
                    text += data[:1]
                    del data[:1]
                    continue
                del data[:FRAME]
                aligned = True
                last_poke = time.time()
                self.on_frame(f)
            while b"\n" in text:  # firmware text replies, e.g. "# worst sample time ..."
                line, _, rest = bytes(text).partition(b"\n")
                text = bytearray(rest)
                m = re.search(r"#.*", line.decode(errors="ignore"))
                if m:
                    self.stats_line = m.group(0).strip()
            if len(text) > 4096:
                del text[:-256]

    def on_frame(self, f):
        seq = f[2]
        vals = [int.from_bytes(f[3 + 2 * i: 5 + 2 * i], "little", signed=True) for i in range(8)]
        now = time.time()
        with self.lock:
            if self.last_seq is not None:
                gap = (seq - self.last_seq) & 0xFF
                if gap > 1:
                    self.dropped += gap - 1
            self.last_seq = seq
            self.buf.append((seq, *vals))
            self.total += 1
            self.times.append(now)
            if self.rec:
                self.rec["file"].write(f"{now - self.rec['t0']:.4f},{seq},{self.label}," + ",".join(map(str, vals)) + "\n")
                self.rec["rows"] += 1

    def send(self, c):
        if self.ser:
            self.ser.write(c.encode())

    def status(self):
        with self.lock:
            t = self.times
            rate = (len(t) - 1) / (t[-1] - t[0]) if len(t) > 1 and t[-1] > t[0] else 0.0
            if not t or time.time() - t[-1] > 1:
                rate = 0.0
            rec = None
            if self.rec:
                rec = dict(name=self.rec["name"], rows=self.rec["rows"], secs=round(time.time() - self.rec["t0"], 1))
            return dict(connected=self.connected, port=self.port, error=self.error, frames=self.total,
                        crc_err=self.crc_err, dropped=self.dropped, rate=round(rate, 1), stats=self.stats_line,
                        label=self.label, rec=rec, pins=self.pins)

    def rec_start(self, note=""):
        os.makedirs(REC_DIR, exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S") + ".csv"
        fh = open(os.path.join(REC_DIR, name), "w")
        fh.write(f"# FMG recording, 200 Hz, millivolts. Pins: {self.pins}\n")
        if note:
            fh.write(f"# note: {note}\n")
        fh.write("t_s,seq,label," + ",".join(f"ch{i}" for i in range(1, 9)) + "\n")
        with self.lock:
            if self.rec:
                self.rec["file"].close()
            self.rec = dict(file=fh, name=name, t0=time.time(), rows=0)
        return name

    def rec_stop(self):
        with self.lock:
            r, self.rec = self.rec, None
        if r:
            r["file"].close()
            return r["name"]
        return None


def rec_note(path):
    """The '# note: ...' line written at the top of a recording, or ''."""
    try:
        with open(path) as fh:
            for _ in range(3):
                line = fh.readline()
                if line.startswith("# note:"):
                    return line[7:].strip()
    except OSError:
        pass
    return ""


def recordings():
    if not os.path.isdir(REC_DIR):
        return []
    out = []
    for n in sorted(os.listdir(REC_DIR), reverse=True):
        if n.endswith(".csv"):
            fp = os.path.join(REC_DIR, n)
            out.append(dict(name=n, kb=round(os.path.getsize(fp) / 1024, 1), note=rec_note(fp)))
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200, extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            with open(PAGE, "rb") as fh:
                self.reply(fh.read(), "text/html; charset=utf-8")
        elif path in ("/dev", "/dev.html"):
            with open(DEV_PAGE, "rb") as fh:
                self.reply(fh.read(), "text/html; charset=utf-8")
        elif path == "/stream":
            self.stream()
        elif path == "/api/status":
            self.reply(LINK.status())
        elif path == "/api/recordings":
            self.reply(recordings())
        elif path == "/api/detector":
            if os.path.isfile(DET_FILE):
                with open(DET_FILE, "rb") as fh:
                    self.reply(fh.read())
            else:
                self.reply({"error": "no detector"}, code=404)
        elif re.fullmatch(r"/recordings/[0-9-]+\.csv", path):
            fp = os.path.join(REC_DIR, os.path.basename(path))
            if os.path.isfile(fp):
                with open(fp, "rb") as fh:
                    self.reply(fh.read(), "text/csv", extra={"Content-Disposition": f'attachment; filename="{os.path.basename(fp)}"'})
            else:
                self.reply({"error": "not found"}, code=404)
        else:
            self.reply({"error": "not found"}, code=404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        path = self.path.split("?")[0]
        if path == "/api/cmd" and body.get("c") == "s":
            LINK.send("s")
            self.reply({"ok": True})
        elif path == "/api/detector":  # the pages send the whole detector after training ({} to clear it)
            if isinstance(body, dict) and body.get("im"):
                with open(DET_FILE + ".tmp", "w") as fh:
                    json.dump(body, fh)
                os.replace(DET_FILE + ".tmp", DET_FILE)
            elif os.path.isfile(DET_FILE):
                os.remove(DET_FILE)
            self.reply({"ok": True})
        elif path == "/api/label" and body.get("label") in LABELS:
            LINK.label = body["label"]
            self.reply({"ok": True})
        elif path == "/api/intent":  # on the RDK, fmg_bridge.py forwards this to the glove; here it is only printed
            print(f"glove command: {body.get('cmd')}", flush=True)
            self.reply({"ok": True, "results": ["laptop: not forwarded"]})
        elif path == "/api/record":
            note = " ".join(str(body.get("note") or "").split())[:120]  # one line, short
            name = LINK.rec_start(note) if body.get("action") == "start" else LINK.rec_stop()
            self.reply({"ok": True, "name": name})
        else:
            self.reply({"error": "bad request"}, code=400)

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        idx = max(0, LINK.total - 2000)  # start with the last 10 s
        try:
            while True:
                with LINK.lock:
                    n = min(LINK.total - idx, len(LINK.buf))
                    rows = list(itertools.islice(LINK.buf, len(LINK.buf) - n, len(LINK.buf))) if n > 0 else []
                    idx = LINK.total
                msg = json.dumps({"s": rows, "st": LINK.status()}, separators=(",", ":"))
                self.wfile.write(f"data: {msg}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class BleLink(Link):
    """The same as Link, but the frames come over Bluetooth LE (see docs/PROTOCOL.md). Needs bleak."""

    def __init__(self, name, pins):
        self.ble_name = name
        super().__init__(None, pins)

    def run(self):
        import asyncio
        asyncio.run(self.ble_main())

    async def ble_main(self):
        import asyncio
        from bleak import BleakClient, BleakScanner
        while True:
            try:
                self.error = f"Looking for {self.ble_name} over Bluetooth..."
                dev = await BleakScanner.find_device_by_name(self.ble_name, timeout=6)
                if not dev:
                    self.error = f"{self.ble_name} not found over Bluetooth. Is the board powered and in range?"
                    continue
                gone = asyncio.Event()
                async with BleakClient(dev, disconnected_callback=lambda _: gone.set()) as c:
                    self.port, self.last_seq = f"Bluetooth {self.ble_name} ({dev.address})", None
                    await c.start_notify(BLE_FRAMES, lambda _, d: self.feed(d))
                    self.connected, self.error = True, ""
                    await gone.wait()
            except Exception as e:  # adapter off, link lost while connecting, ...
                self.error = f"Bluetooth: {e}"
            self.connected = False
            await asyncio.sleep(1)

    def feed(self, data):
        for k in range(0, len(data) - FRAME + 1, FRAME):  # notifications carry whole frames
            f = bytes(data[k:k + FRAME])
            if f[:2] == SYNC and crc8(f[2:19]) == f[19]:
                self.on_frame(f)
            else:
                self.crc_err += 1

    def send(self, c):
        pass  # no commands over Bluetooth; timing stats need USB


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="serial port (default: first USB serial port found)")
    ap.add_argument("--http", type=int, default=8090, help="web port (default 8090)")
    ap.add_argument("--pins", default="ch1..ch8 = GPIO1..GPIO8", help="pin map, saved in every recording")
    ap.add_argument("--ble", nargs="?", const=BLE_NAME, metavar="NAME",
                    help=f"read over Bluetooth LE from the board advertising as NAME (default {BLE_NAME})")
    a = ap.parse_args()
    LINK = BleLink(a.ble, a.pins) if a.ble else Link(a.port, a.pins)
    srv = ThreadingHTTPServer(("0.0.0.0", a.http), Handler)
    srv.daemon_threads = True
    print(f"FMG live view on http://localhost:{a.http}  (recordings go to {REC_DIR})", flush=True)
    srv.serve_forever()
