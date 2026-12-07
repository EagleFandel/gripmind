#!/usr/bin/env python3
"""FMG bridge on RDK X5: armband link + detector page + intent -> actuator.

Link: prefers ESP32 USB CDC (send 'u', binary 20-byte frames @200 Hz);
falls back to BLE (FMG-Band, bleak). Frame format: docs/PROTOCOL.md in
ddc2026-fmg (AA 55 seq ch1..ch8 crc8).

Serves the FMG detector page (fmg_live.html: LDA calibration + intent
recognition in the browser) at /live, and the dev page (fmg_dev.html: every
test, recordings, link stats, detector switches) at /dev, with the same SSE /stream and
recording API as the vendor fmg_live.py — the page POSTs each glove
command back to /api/intent, same origin.

Intent in: POST /api/intent {"cmd": "grip"|"release"} (CORS *). Forwarded
to the actuator backend(s) in config:
  grip    -> servo /api/macro grip      | pneumatic /api/macro grip
  release -> servo /api/macro open      | pneumatic /api/macro release

Serves status page on 0.0.0.0:8082. Config: fmg_config.json.
Recordings: ./recordings/*.csv (200 Hz, labelled; used to train the LDA).
"""
import asyncio
import glob
import itertools
import json
import os
import re
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial

BASE = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(BASE, 'fmg_config.json')
REC_DIR = os.path.join(BASE, 'recordings')
DET_FILE = os.path.join(BASE, 'fmg_detector.json')  # the pages' trained detector, so a reload or another browser keeps it

SERVO_API = 'http://127.0.0.1:8081/api/macro'
PNEU_API = 'http://127.0.0.1:8080/api/macro'
BLE_NAME = 'FMG-Band'
BLE_FRAMES_UUID = '7fa40002-fa32-4c6a-99b4-599d4fe322ef'
FRAME = 20
BUF_KEEP = 200 * 120   # two minutes of frames for the detector page
PINS = 'ch1..ch8 = GPIO1..GPIO8'
LABELS = ('rest', 'grip', 'release', 'other')

DEFAULT_CONF = {'backend': 'servo'}   # servo | pneumatic | both | off

_conf = None
_link = {'source': None, 'port': None, 'fps': 0.0, 'mv': [0] * 8, 'lost': 0,
         'bad': 0, 'last_seq': None, 'error': None}
_intent = {'last': None, 'ts': 0.0}
_log = deque(maxlen=20)
_frame_count = 0
_fps_tick = time.time()
_usb_active = threading.Event()
_usb_ser = None
_buf = deque(maxlen=BUF_KEEP)   # (seq, ch1..ch8) for the SSE relay
_buf_lock = threading.Lock()
_total = 0
_label = 'rest'
_rec = None   # {'file', 'name', 't0', 'rows'}


def load_conf():
    global _conf
    try:
        with open(CONF_PATH, encoding='utf-8') as fh:
            saved = json.load(fh)
    except Exception:
        saved = {}
    _conf = dict(DEFAULT_CONF)
    _conf.update({k: v for k, v in saved.items() if k in DEFAULT_CONF})
    return _conf


def save_conf():
    with open(CONF_PATH, 'w', encoding='utf-8') as fh:
        json.dump(_conf, fh, ensure_ascii=False, indent=2)


def crc8(data):
    c = 0
    for v in data:
        c ^= v
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


def on_frame(seq, mv):
    global _frame_count, _total
    if _link['last_seq'] is not None:
        _link['lost'] += ((seq - _link['last_seq']) & 0xFF) - 1
    _link['last_seq'] = seq
    _link['mv'] = mv
    _frame_count += 1
    with _buf_lock:
        _buf.append((seq, *mv))
        _total += 1
        if _rec:
            _rec['file'].write(
                f"{time.time() - _rec['t0']:.4f},{seq},{_label},"
                + ','.join(map(str, mv)) + '\n')
            _rec['rows'] += 1


def live_status():
    """Status dict in the shape the detector page (fmg_live.html) expects."""
    with _buf_lock:
        rec = None
        if _rec:
            rec = {'name': _rec['name'], 'rows': _rec['rows'],
                   'secs': round(time.time() - _rec['t0'], 1)}
    return {'connected': _link['source'] is not None,
            'port': _link['port'] or '',
            'error': _link['error'] or '', 'frames': _total,
            'crc_err': _link['bad'], 'dropped': _link['lost'],
            'rate': _link['fps'], 'stats': '',
            'label': _label, 'rec': rec, 'pins': PINS}


def rec_start(note=''):
    global _rec
    os.makedirs(REC_DIR, exist_ok=True)
    name = time.strftime('%Y%m%d-%H%M%S') + '.csv'
    fh = open(os.path.join(REC_DIR, name), 'w')
    fh.write(f'# FMG recording, 200 Hz, millivolts. Pins: {PINS}\n')
    if note:
        fh.write(f'# note: {note}\n')
    fh.write('t_s,seq,label,' + ','.join(f'ch{i}' for i in range(1, 9)) + '\n')
    with _buf_lock:
        if _rec:
            _rec['file'].close()
        _rec = {'file': fh, 'name': name, 't0': time.time(), 'rows': 0}
    return name


def rec_stop():
    global _rec
    with _buf_lock:
        r, _rec = _rec, None
    if r:
        r['file'].close()
        return r['name']
    return None


def rec_note(path):
    try:
        with open(path, encoding='utf-8') as fh:
            for _ in range(3):
                line = fh.readline()
                if line.startswith('# note:'):
                    return line[7:].strip()
    except OSError:
        pass
    return ''


def recordings():
    if not os.path.isdir(REC_DIR):
        return []
    out = []
    for n in sorted(os.listdir(REC_DIR), reverse=True):
        if n.endswith('.csv'):
            fp = os.path.join(REC_DIR, n)
            out.append({'name': n, 'kb': round(os.path.getsize(fp) / 1024, 1),
                        'note': rec_note(fp)})
    return out


def send_cmd(c):
    """Forward a one-letter firmware command over USB (no-op on BLE)."""
    s = _usb_ser
    if s:
        try:
            s.write(c.encode())
        except Exception:
            pass


def feed_bytes(buf):
    """Parse whole frames from a byte buffer; return remaining bytes."""
    while len(buf) >= FRAME:
        i = buf.find(b'\xAA\x55')
        if i < 0:
            return b''
        buf = buf[i:]
        if len(buf) < FRAME:
            return buf
        f = buf[:FRAME]
        if crc8(f[2:19]) == f[19]:
            seq = f[2]
            mv = [int.from_bytes(f[3 + 2 * j:5 + 2 * j], 'little', signed=True)
                  for j in range(8)]
            on_frame(seq, mv)
            buf = buf[FRAME:]
        else:
            _link['bad'] += 1
            buf = buf[2:]
    return buf


def usb_candidate_ports():
    """Probe only the FMG's Espressif USB identity or an explicit override."""
    explicit = os.environ.get('FMG_PORT')
    if explicit:
        return [explicit]
    return sorted(p for p in glob.glob('/dev/serial/by-id/*')
                  if 'Espressif_' in os.path.basename(p))


def usb_source():
    """Probe FMG ports for the ESP32 binary stream; read frames."""
    global _usb_ser
    while True:
        ser = None
        for port in usb_candidate_ports():
            try:
                s = serial.Serial(port, 115200, timeout=0.1, write_timeout=1)
                s.reset_input_buffer()
                s.write(b'u')
                s.flush()
                time.sleep(0.35)
                probe = s.read(200)
                if b'\xAA\x55' in probe:
                    ser = s
                    _usb_active.set()
                    _usb_ser = s
                    _link['source'] = 'usb'
                    _link['port'] = port
                    _link['error'] = None
                    _link['last_seq'] = None
                    break
                s.close()
            except Exception:
                continue
        if ser is None:
            if _link['source'] != 'ble':
                _link['source'] = None
            time.sleep(3)
            continue
        buf = b''
        try:
            while True:
                chunk = ser.read(512)
                if chunk:
                    buf = feed_bytes(buf + chunk)
                else:
                    time.sleep(0.01)
        except Exception as e:
            _link['error'] = f'USB 断开: {e}'
        try:
            ser.close()
        except Exception:
            pass
        _usb_ser = None
        _usb_active.clear()
        if _link['source'] == 'usb':
            _link['source'] = None
            _link['port'] = None
        time.sleep(1)


def ble_source():
    """BLE fallback: connect to FMG-Band when USB is absent."""
    async def run():
        from bleak import BleakClient, BleakScanner
        while True:
            if _usb_active.is_set():
                await asyncio.sleep(2)
                continue
            try:
                dev = await BleakScanner.find_device_by_name(BLE_NAME, timeout=8)
                if not dev:
                    await asyncio.sleep(2)
                    continue
                gone = asyncio.Event()

                def on_notify(_, data):
                    feed_bytes(bytes(data))

                async with BleakClient(
                        dev, disconnected_callback=lambda _: gone.set()) as c:
                    await c.start_notify(BLE_FRAMES_UUID, on_notify)
                    _link['source'] = 'ble'
                    _link['port'] = f'Bluetooth {BLE_NAME} ({dev.address})'
                    _link['error'] = None
                    _link['last_seq'] = None
                    while not gone.is_set() and not _usb_active.is_set():
                        await asyncio.sleep(0.5)
            except Exception as e:
                _link['error'] = f'BLE: {e}'
            if _link['source'] == 'ble':
                _link['source'] = None
                _link['port'] = None
            await asyncio.sleep(1)

    try:
        asyncio.run(run())
    except Exception as e:
        _link['error'] = f'BLE 线程退出: {e}'


def fps_counter():
    global _frame_count, _fps_tick
    while True:
        time.sleep(1)
        now = time.time()
        dt = now - _fps_tick
        if dt > 0:
            _link['fps'] = round(_frame_count / dt, 1)
        _frame_count = 0
        _fps_tick = now


def forward(cmd):
    backend = _conf['backend']
    calls = []
    if backend in ('servo', 'both'):
        calls.append(('舵机', SERVO_API, {'action': 'grip' if cmd == 'grip' else 'open'}))
    if backend in ('pneumatic', 'both'):
        calls.append(('气动', PNEU_API, {'action': 'grip' if cmd == 'grip' else 'release'}))
    results = []
    for name, url, payload in calls:
        try:
            body = json.dumps(payload).encode()
            req = urllib.request.Request(
                url, data=body, headers={'Content-Type': 'application/json'})
            r = json.loads(urllib.request.urlopen(req, timeout=2).read())
            results.append(f'{name}:{"ok" if r.get("ok") else r.get("error")}')
        except Exception as e:
            results.append(f'{name}:离线({e.__class__.__name__})')
    return results or ['backend=off，未转发']


def do_intent(cmd):
    if cmd not in ('grip', 'release'):
        return ['未知指令']
    results = forward(cmd)
    _intent['last'] = cmd
    _intent['ts'] = time.time()
    _log.appendleft({'t': time.strftime('%H:%M:%S'), 'cmd': cmd,
                     'results': results})
    return results


def actuator_health():
    out = {}
    for key, url in (('servo', 'http://127.0.0.1:8081/api/status'),
                     ('pneumatic', 'http://127.0.0.1:8080/api/status')):
        try:
            r = json.loads(urllib.request.urlopen(url, timeout=1).read())
            out[key] = bool(r.get('ok'))
        except Exception:
            out[key] = False
    return out


PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FMG 桥接</title>
<style>
  :root { --bg:#f5f4ed; --ink:#1B365D; --ok:#2e7d32; --warn:#b26a00; --bad:#b3261e; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:#26251f; font-family:"TsangerJinKai02","Source Han Serif SC",serif; }
  main { max-width:760px; margin:0 auto; padding:20px 16px 60px; }
  h1 { color:var(--ink); font-size:26px; margin:8px 0 2px; }
  .sub { color:#6b675c; font-size:13px; margin-bottom:18px; }
  .card { background:#fff; border:1px solid #ddd8c8; border-radius:10px; padding:16px; margin-bottom:14px; }
  .card h2 { margin:0 0 12px; font-size:17px; color:var(--ink); }
  .row { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
  button { font-family:inherit; cursor:pointer; border:none; border-radius:8px; }
  .big { flex:1; min-width:110px; padding:18px 6px; font-size:19px; color:#fff; }
  .grip { background:var(--ok); } .rel { background:#1565c0; }
  .small { padding:8px 14px; font-size:14px; background:#eceadf; color:#333; }
  .badge { display:inline-block; padding:2px 10px; border-radius:12px; font-size:13px; background:#eceadf; }
  .badge.on { background:var(--ok); color:#fff; } .badge.error { background:var(--warn); color:#fff; }
  .chbar { display:flex; align-items:center; gap:8px; margin:3px 0; font-family:ui-monospace,monospace; font-size:12px; }
  .chbar .n { width:30px; color:#555; }
  .chbar .track { flex:1; height:12px; background:#e4e0d0; border-radius:6px; overflow:hidden; }
  .chbar .fill { height:100%; background:var(--ink); transition:width .15s linear; }
  .chbar .v { width:70px; text-align:right; color:#555; }
  .kv { font-family:ui-monospace,monospace; font-size:12px; color:#555; }
  .log { font-family:ui-monospace,monospace; font-size:12px; max-height:200px; overflow-y:auto; }
  .log div { padding:2px 0; border-bottom:1px dashed #e4e0d0; }
  .hint { font-size:12px; color:#8a8578; margin-top:6px; }
  select { font-family:ui-monospace,monospace; font-size:13px; padding:6px 8px; border:1px solid #c9c4b2; border-radius:6px; background:#fbfaf5; }
  #toast { position:fixed; left:50%; bottom:18px; transform:translateX(-50%); background:#333; color:#fff; padding:8px 16px; border-radius:8px; font-size:14px; opacity:0; transition:opacity .3s; pointer-events:none; max-width:90vw; }
</style>
</head>
<body>
<main>
  <h1>FMG 桥接 <span class="badge" id="conn">…</span></h1>
  <div class="sub">RDK X5 · 臂环 → 意图 → 执行端 · <a href="/live" style="color:#1565c0">检测/校准页 ↗</a> · <a href="/dev" style="color:#1565c0">开发页 ↗</a> · <span id="clock"></span></div>

  <div class="card">
    <h2>臂环链路</h2>
    <div class="kv" id="linkinfo">—</div>
    <div id="channels" style="margin-top:10px"></div>
  </div>

  <div class="card">
    <h2>意图测试</h2>
    <div class="row">
      <button class="big grip" onclick="intent('grip')">模拟 握紧</button>
      <button class="big rel" onclick="intent('release')">模拟 张开</button>
    </div>
    <div class="kv" id="lastintent" style="margin-top:8px">—</div>
    <div class="log" id="log" style="margin-top:8px"></div>
    <div class="hint">正式链路：检测页面 POST /api/intent {"cmd":"grip"|"release"}（已开 CORS）。这里两个按钮用来在没接 LDA 页面时验证转发。</div>
  </div>

  <div class="card">
    <h2>执行端</h2>
    <div class="row">
      <select id="backend" onchange="saveBackend()">
        <option value="servo">舵机外骨骼</option>
        <option value="pneumatic">气动软体手套</option>
        <option value="both">两路都驱动</option>
        <option value="off">不转发（只监听）</option>
      </select>
      <span class="kv" id="health">—</span>
    </div>
    <div class="hint">grip → 舵机「握紧」/气动「充气」；release → 舵机「张开」/气动「放气」。</div>
  </div>
</main>
<div id="toast"></div>
<script>
function toast(msg, bad) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.style.background = bad ? '#b3261e' : '#333'; t.style.opacity = 1;
  setTimeout(() => t.style.opacity = 0, 2500);
}
async function api(path, body) {
  const r = await fetch(path, body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {});
  return r.json();
}
async function intent(cmd) {
  const r = await api('/api/intent', {cmd});
  toast(r.ok ? r.results.join('；') : ('失败: ' + r.error), !r.ok);
  refresh();
}
async function saveBackend() {
  const r = await api('/api/config', {backend: document.getElementById('backend').value});
  toast(r.ok ? '已保存' : ('失败: ' + r.error), !r.ok);
}
async function refresh() {
  try {
    const s = await api('/api/status');
    const c = document.getElementById('conn');
    c.textContent = s.source === 'usb' ? 'USB 已连' : s.source === 'ble' ? 'BLE 已连' : (s.error || '等待臂环');
    c.className = 'badge ' + (s.source ? 'on' : 'error');
    document.getElementById('linkinfo').textContent =
      `${s.fps} 帧/秒 · 丢帧 ${s.lost} · 坏帧 ${s.bad}`;
    const chs = document.getElementById('channels');
    chs.innerHTML = s.mv.map((v, i) =>
      `<div class="chbar"><span class="n">ch${i+1}</span><div class="track"><div class="fill" style="width:${Math.min(100, v/33)}%"></div></div><span class="v">${v} mV</span></div>`).join('');
    document.getElementById('lastintent').textContent =
      s.last_intent ? `最近意图：${s.last_intent.cmd} @ ${s.last_intent.t}` : '暂无意图';
    document.getElementById('log').innerHTML = s.log.map(e =>
      `<div>${e.t} <b>${e.cmd}</b> → ${e.results.join('；')}</div>`).join('');
    document.getElementById('backend').value = s.backend;
    document.getElementById('health').textContent =
      `舵机页 ${s.actuators.servo ? '在线' : '离线'} · 气动页 ${s.actuators.pneumatic ? '在线' : '离线'}`;
  } catch (e) {}
}
refresh();
setInterval(refresh, 500);
setInterval(() => document.getElementById('clock').textContent = new Date().toLocaleTimeString(), 1000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')

    def log_message(self, fmt, *args):
        pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
        self.end_headers()

    def _send(self, body, ctype, code=200, extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, name, ctype):
        fp = os.path.join(BASE, name)
        if not os.path.isfile(fp):
            return self._json({'ok': False, 'error': f'{name} not deployed'}, 404)
        with open(fp, 'rb') as fh:
            self._send(fh.read(), ctype)

    def stream(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        idx = max(0, _total - 2000)   # start with the last 10 s
        try:
            while True:
                with _buf_lock:
                    n = min(_total - idx, len(_buf))
                    rows = (list(itertools.islice(_buf, len(_buf) - n, len(_buf)))
                            if n > 0 else [])
                    idx = _total
                msg = json.dumps({'s': rows, 'st': live_status()},
                                 separators=(',', ':'))
                self.wfile.write(f'data: {msg}\n\n'.encode())
                self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/' or path.startswith('/index'):
            self._send(PAGE.encode('utf-8'), 'text/html; charset=utf-8')
        elif path in ('/live', '/live.html'):
            self._serve_file('fmg_live.html', 'text/html; charset=utf-8')
        elif path in ('/dev', '/dev.html'):
            self._serve_file('fmg_dev.html', 'text/html; charset=utf-8')
        elif path.rstrip('/') in ('/console', '/console.html'):
            # the console is panel.py on :8083, not this server: send the browser there
            host = (self.headers.get('Host') or 'localhost').rsplit(':', 1)[0]
            self.send_response(302)
            self.send_header('Location', f'http://{host}:8083/console')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif path in ('/wiring', '/wiring.html'):
            self._serve_file('wiring.html', 'text/html; charset=utf-8')
        elif path == '/stream':
            self.stream()
        elif path == '/api/status':
            self._json({'ok': True, **_link, 'backend': _conf['backend'],
                        'last_intent': (_log[0] if _log else None),
                        'log': list(_log)[:10],
                        'actuators': actuator_health()})
        elif path == '/api/config':
            self._json(_conf)
        elif path == '/api/recordings':
            self._json(recordings())
        elif path == '/api/detector':
            if os.path.isfile(DET_FILE):
                with open(DET_FILE, 'rb') as fh:
                    self._send(fh.read(), 'application/json')
            else:
                self._json({'ok': False, 'error': 'no detector'}, 404)
        elif re.fullmatch(r'/recordings/[0-9-]+\.csv', path):
            fp = os.path.join(REC_DIR, os.path.basename(path))
            if os.path.isfile(fp):
                with open(fp, 'rb') as fh:
                    self._send(fh.read(), 'text/csv', extra={
                        'Content-Disposition':
                        f'attachment; filename="{os.path.basename(fp)}"'})
            else:
                self._json({'ok': False, 'error': 'not found'}, 404)
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)

    def do_POST(self):
        global _label
        try:
            body = self._body()
        except Exception:
            return self._json({'ok': False, 'error': 'bad json'}, 400)
        path = self.path.split('?')[0]
        if path == '/api/intent':
            cmd = body.get('cmd')
            if cmd == 'open':
                cmd = 'release'
            results = do_intent(cmd)
            self._json({'ok': True, 'results': results})
        elif path == '/api/config':
            if 'backend' in body and body['backend'] in ('servo', 'pneumatic', 'both', 'off'):
                _conf['backend'] = body['backend']
                save_conf()
            self._json({'ok': True})
        elif path == '/api/detector':
            # the pages send the whole detector after training ({} to clear it)
            if isinstance(body, dict) and body.get('im'):
                tmp = DET_FILE + '.tmp'
                with open(tmp, 'w') as fh:
                    json.dump(body, fh)
                os.replace(tmp, DET_FILE)
            elif os.path.isfile(DET_FILE):
                os.remove(DET_FILE)
            self._json({'ok': True})
        elif path == '/api/label':
            if body.get('label') in LABELS:
                _label = body['label']
            self._json({'ok': True})
        elif path == '/api/record':
            note = ' '.join(str(body.get('note') or '').split())[:120]
            name = rec_start(note) if body.get('action') == 'start' else rec_stop()
            self._json({'ok': True, 'name': name})
        elif path == '/api/cmd':
            if body.get('c') == 's':
                send_cmd('s')
            self._json({'ok': True})
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)


def main():
    load_conf()
    threading.Thread(target=fps_counter, daemon=True).start()
    threading.Thread(target=usb_source, daemon=True).start()
    try:
        import bleak  # noqa: F401
        threading.Thread(target=ble_source, daemon=True).start()
    except ImportError:
        _link['error'] = 'bleak 未安装，仅 USB'
    srv = ThreadingHTTPServer(('0.0.0.0', 8082), Handler)
    print('serving on 0.0.0.0:8082', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
