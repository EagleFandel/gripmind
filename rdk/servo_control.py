#!/usr/bin/env python3
"""RDK X5 web control for a Feetech ST3215 bus servo (Waveshare USB adapter).

Serves a single-page UI on 0.0.0.0:8081: live position/load/voltage/temp,
open/grip macros, jog buttons for finding end stops, editable limits.
Protocol: FF FF ID LEN INST PARAMS CHK (CHK = ~sum & 0xFF), 1 Mbps.
Config persists to servo_config.json next to this file.
"""
import glob
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import serial

BASE = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(BASE, 'servo_config.json')

INST_PING = 0x01
INST_READ = 0x02
INST_WRITE = 0x03
REG_TORQUE = 0x28
REG_GOAL_POS = 0x2A
REG_PRESENT_POS = 0x38
REG_PRESENT_LOAD = 0x3C
REG_PRESENT_VOLT = 0x3E
REG_PRESENT_TEMP = 0x3F
REG_MOVING = 0x42

DEFAULT_CONF = {
    'servo_id': 1,
    'baud': 1000000,
    'open_pos': 4074,
    'grip_pos': 2048,
    'speed': 300,
    'min_limit': 500,
    'max_limit': 4095,
    'max_load': 600,
}

_conf = None
_ser = None
_ser_lock = threading.Lock()
_over_count = 0
_state = {'pos': None, 'load': None, 'load_dir': None, 'volt': None,
          'temp': None, 'moving': None, 'port': None, 'error': None,
          'tripped': False}


def load_conf():
    global _conf
    try:
        with open(CONF_PATH, encoding='utf-8') as fh:
            saved = json.load(fh)
    except Exception:
        saved = {}
    _conf = dict(DEFAULT_CONF)
    for k in DEFAULT_CONF:
        if saved.get(k) is not None:
            _conf[k] = saved[k]
    return _conf


def save_conf():
    with open(CONF_PATH, 'w', encoding='utf-8') as fh:
        json.dump(_conf, fh, ensure_ascii=False, indent=2)


def checksum(buf):
    return (~sum(buf)) & 0xFF


def txrx(ser, pkt, expect_len):
    ser.reset_input_buffer()
    ser.write(pkt)
    ser.flush()
    deadline = time.time() + 0.08
    buf = b''
    while len(buf) < expect_len and time.time() < deadline:
        chunk = ser.read(expect_len - len(buf))
        if chunk:
            buf += chunk
    return buf


def ping(ser, sid):
    pkt = bytes([0xFF, 0xFF, sid, 0x02, INST_PING])
    pkt += bytes([checksum(pkt[2:])])
    r = txrx(ser, pkt, 6)
    return len(r) == 6 and r[0] == 0xFF and r[1] == 0xFF and r[2] == sid


def write_reg(ser, sid, addr, data):
    params = bytes([addr]) + bytes(data)
    pkt = bytes([0xFF, 0xFF, sid, len(params) + 2, INST_WRITE]) + params
    pkt += bytes([checksum(pkt[2:])])
    ser.reset_input_buffer()
    ser.write(pkt)
    ser.flush()
    time.sleep(0.01)  # Give servo time to process


def write_pos_speed(ser, sid, pos, speed):
    """Write position and speed together - ST3215 needs both to move."""
    params = bytes([0x2A, pos & 0xFF, (pos >> 8) & 0xFF,
                    speed & 0xFF, (speed >> 8) & 0xFF])
    pkt = bytes([0xFF, 0xFF, sid, len(params) + 2, INST_WRITE]) + params
    pkt += bytes([checksum(pkt[2:])])
    ser.reset_input_buffer()
    ser.write(pkt)
    ser.flush()
    time.sleep(0.01)


def read_reg(ser, sid, addr, nbytes):
    params = bytes([addr, nbytes])
    pkt = bytes([0xFF, 0xFF, sid, 0x04, INST_READ]) + params
    pkt += bytes([checksum(pkt[2:])])
    r = txrx(ser, pkt, 6 + nbytes)
    if len(r) != 6 + nbytes or r[0] != 0xFF or r[1] != 0xFF or r[2] != sid:
        return None
    return r[5:5 + nbytes]


def candidate_ports():
    """Only probe the known servo adapter; never poke FMG or Voloo ports."""
    explicit = os.environ.get('SERVO_PORT')
    if explicit:
        return [explicit]
    return [p for p in glob.glob('/dev/serial/by-id/*')
            if '1a86_USB_Single_Serial' in os.path.basename(p)]


def find_servo():
    """Scan likely servo ports for the configured servo ID at multiple bauds."""
    sid = _conf['servo_id']
    # URT2 and Waveshare both default to 1Mbps; try that first, then fallback
    bauds = [_conf['baud'], 115200, 57600, 500000, 250000]
    ports = candidate_ports()
    for port in ports:
        for baud in bauds:
            try:
                ser = serial.Serial(port, baud, timeout=0.08,
                                    write_timeout=0.3)
            except Exception:
                continue
            try:
                if ping(ser, sid):
                    _state['port'] = f'{port}@{baud}'
                    _state['error'] = None
                    return ser
            except Exception:
                pass
            ser.close()
    _state['error'] = f'未找到舵机 ID={sid}'
    return None


def poll_once(ser):
    sid = _conf['servo_id']
    pos = read_reg(ser, sid, REG_PRESENT_POS, 2)
    if pos is None:
        return False
    _state['pos'] = pos[0] | (pos[1] << 8)
    load = read_reg(ser, sid, REG_PRESENT_LOAD, 2)
    if load:
        raw = load[0] | (load[1] << 8)
        _state['load'] = raw & 0x3FF
        _state['load_dir'] = -1 if raw & 0x400 else 1
    volt = read_reg(ser, sid, REG_PRESENT_VOLT, 1)
    if volt:
        _state['volt'] = volt[0] / 10.0
    temp = read_reg(ser, sid, REG_PRESENT_TEMP, 1)
    if temp:
        _state['temp'] = temp[0]
    mv = read_reg(ser, sid, REG_MOVING, 1)
    if mv:
        _state['moving'] = bool(mv[0])
    return True


def poller():
    global _ser, _over_count
    fails = 0
    while True:
        if _ser is None:
            new_ser = find_servo()
            with _ser_lock:
                _ser = new_ser
            if new_ser is None:
                time.sleep(2)
                continue
        with _ser_lock:
            try:
                ok = poll_once(_ser)
            except Exception:
                ok = False
        if ok:
            fails = 0
            _state['error'] = None
            if (_state['load'] is not None
                    and _state['load'] > int(_conf['max_load'])):
                _over_count += 1
                if _over_count >= 3 and not _state['tripped']:
                    with _ser_lock:
                        try:
                            write_reg(_ser, _conf['servo_id'], REG_TORQUE, [0])
                        except Exception:
                            pass
                    _state['tripped'] = True
            else:
                _over_count = 0
        else:
            fails += 1
            if fails > 5:
                with _ser_lock:
                    try:
                        _ser.close()
                    except Exception:
                        pass
                    _ser = None
                _state['error'] = '舵机掉线，重扫中'
        time.sleep(0.3)


def do_move(pos, raw=False):
    if raw:
        lo, hi = 0, 4095
    else:
        lo, hi = int(_conf['min_limit']), int(_conf['max_limit'])
    pos = max(lo, min(hi, int(pos)))
    with _ser_lock:
        if _ser is None:
            return '舵机未连接'
        try:
            sid = _conf['servo_id']
            write_reg(_ser, sid, REG_TORQUE, [1])
            sp = int(_conf['speed'])
            # ST3215: write position(2B) + speed(2B) together
            write_pos_speed(_ser, sid, pos, sp)
        except Exception as e:
            return f'写入失败: {e}'
    _state['target'] = pos
    _state['tripped'] = False
    return None


def do_torque(on):
    with _ser_lock:
        if _ser is None:
            return '舵机未连接'
        try:
            write_reg(_ser, _conf['servo_id'], REG_TORQUE, [1 if on else 0])
        except Exception as e:
            return f'写入失败: {e}'
    _state['tripped'] = False
    return None


PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>舵机抓握控制</title>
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
  .big { flex:1; min-width:110px; padding:22px 6px; font-size:20px; color:#fff; }
  .grip { background:var(--ok); } .open { background:#1565c0; } .estop { background:var(--bad); }
  .small { padding:8px 14px; font-size:14px; background:#eceadf; color:#333; }
  .small:hover { background:#e0ddcf; }
  .badge { display:inline-block; padding:2px 10px; border-radius:12px; font-size:13px; background:#eceadf; }
  .badge.on { background:var(--ok); color:#fff; } .badge.error { background:var(--warn); color:#fff; }
  label { font-size:13px; color:#555; display:block; margin:8px 0 2px; }
  input { font-family:ui-monospace,monospace; font-size:13px; padding:6px 8px; border:1px solid #c9c4b2; border-radius:6px; background:#fbfaf5; width:80px; }
  .posbig { font-size:56px; font-family:ui-monospace,monospace; color:var(--ink); line-height:1; }
  .bar { height:16px; background:#e4e0d0; border-radius:8px; position:relative; margin-top:12px; cursor:pointer; touch-action:none; }
  .bar .dot { position:absolute; top:-3px; width:8px; height:22px; border-radius:4px; background:var(--ink); transition:left .15s linear; }
  .bar .zone { position:absolute; top:0; height:100%; background:#c9d6c3; border-radius:8px; }
  .bar .tgt { position:absolute; top:-5px; width:3px; height:26px; background:var(--warn); display:none; }
  #trip { display:none; background:#fbe6e4; border:1px solid var(--bad); color:var(--bad); border-radius:8px; padding:10px 14px; margin-bottom:14px; font-size:14px; }
  .kv { font-family:ui-monospace,monospace; font-size:12px; color:#555; margin-top:6px; }
  .hint { font-size:12px; color:#8a8578; margin-top:6px; }
  #toast { position:fixed; left:50%; bottom:18px; transform:translateX(-50%); background:#333; color:#fff; padding:8px 16px; border-radius:8px; font-size:14px; opacity:0; transition:opacity .3s; pointer-events:none; max-width:90vw; }
</style>
</head>
<body>
<main>
  <h1>舵机抓握控制 <span class="badge" id="conn">…</span></h1>
  <div class="sub">RDK X5 · ST3215 @ <span id="port">…</span> · <span id="clock"></span></div>

  <div id="trip">过载保护触发：负载持续超限，已自动松力矩。任意移动操作可重新使能。</div>
  <div class="card">
    <div class="posbig"><span id="pos">—</span></div>
    <div class="bar" id="bar"><div class="zone" id="zone"></div><div class="dot" id="dot"></div><div class="tgt" id="tgt"></div></div>
    <div class="kv" id="kv">—</div>
    <div class="hint">进度条可以直接按住拖动，舵机跟着走（受上下限位保护）。</div>
  </div>

  <div class="card">
    <h2>动作</h2>
    <div class="row">
      <button class="big open" onclick="macro('open')">张开</button>
      <button class="big grip" onclick="macro('grip')">握紧</button>
      <button class="big estop" onclick="torque(false)">松力矩</button>
    </div>
    <h2 style="margin-top:16px">步进（找端点用）</h2>
    <div class="row">
      <button class="small" onclick="jog(-500)">−500</button>
      <button class="small" onclick="jog(-100)">−100</button>
      <button class="small" onclick="jog(-25)">−25</button>
      <button class="small" onclick="jog(25)">+25</button>
      <button class="small" onclick="jog(100)">+100</button>
      <button class="small" onclick="jog(500)">+500</button>
      <button class="small" onclick="setHere('open_pos')">当前=张开</button>
      <button class="small" onclick="setHere('grip_pos')">当前=握紧</button>
      <button class="small" onclick="setHere('min_limit')">当前=下限</button>
      <button class="small" onclick="setHere('max_limit')">当前=上限</button>
    </div>
  </div>

  <div class="card">
    <h2>参数</h2>
    <div class="row">
      <span><label>张开位置</label><input id="open_pos" type="number"></span>
      <span><label>握紧位置</label><input id="grip_pos" type="number"></span>
      <span><label>速度</label><input id="speed" type="number"></span>
      <span><label>下限位</label><input id="min_limit" type="number"></span>
      <span><label>上限位</label><input id="max_limit" type="number"></span>
      <span><label>过载阈值</label><input id="max_load" type="number"></span>
      <button class="small" onclick="saveConf()" style="margin-top:18px">保存</button>
    </div>
    <div class="hint">步进不受限位钳制（只限 0–4095），就是用来探边界的：机构吃劲/负载飙升就停，到位后点「当前=上限/下限」直接存。张开/握紧宏仍被钳在限位内保安全。所有参数改动即保存，不用点按钮。松力矩=断电放松，可手掰。过载阈值：负载持续约 1 秒超过它自动松力矩防夹伤（0–1000 ≈ 堵转力矩千分比，默认 600）。</div>
  </div>
</main>
<div id="toast"></div>
<script>
let CONF = null, POS = null;
function toast(msg, bad) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.style.background = bad ? '#b3261e' : '#333'; t.style.opacity = 1;
  setTimeout(() => t.style.opacity = 0, 2500);
}
async function api(path, body) {
  const r = await fetch(path, body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {});
  return r.json();
}
async function macro(a) {
  const r = await api('/api/macro', {action:a});
  toast(r.ok ? '已执行' : ('失败: ' + r.error), !r.ok);
}
async function torque(on) {
  const r = await api('/api/torque', {on});
  toast(r.ok ? (on ? '力矩开' : '已松力矩') : ('失败: ' + r.error), !r.ok);
}
async function jog(d) {
  if (POS == null) return;
  const r = await api('/api/move', {pos: POS + d, raw: true});
  if (!r.ok) toast('失败: ' + r.error, true);
}
async function setHere(k) {
  if (POS == null) return;
  CONF[k] = POS;
  const r = await api('/api/config', CONF);
  toast(r.ok ? `${k} = ${POS} 已保存` : ('失败: ' + r.error), !r.ok);
  fill();
}
async function saveConf() {
  for (const k of ['open_pos','grip_pos','speed','min_limit','max_limit','max_load'])
    CONF[k] = parseInt(document.getElementById(k).value) || CONF[k];
  const r = await api('/api/config', CONF);
  toast(r.ok ? '已保存' : ('失败: ' + r.error), !r.ok);
}
function fill() {
  for (const k of ['open_pos','grip_pos','speed','min_limit','max_limit','max_load'])
    document.getElementById(k).value = CONF[k];
  const lo = Math.min(CONF.open_pos, CONF.grip_pos), hi = Math.max(CONF.open_pos, CONF.grip_pos);
  const z = document.getElementById('zone');
  z.style.left = (lo/4095*100) + '%';
  z.style.width = ((hi-lo)/4095*100) + '%';
}
async function refresh() {
  try {
    const s = await api('/api/status');
    POS = s.pos;
    document.getElementById('pos').textContent = s.pos == null ? '—' : s.pos;
    document.getElementById('dot').style.left = s.pos == null ? '0%' : (s.pos/4095*100) + '%';
    const ld = s.load == null ? '—' : ((s.load_dir < 0 ? '−' : '') + s.load);
    document.getElementById('kv').textContent =
      `负载 ${ld} · 电压 ${s.volt == null ? '—' : s.volt.toFixed(1)+'V'} · 温度 ${s.temp ?? '—'}°C · ${s.moving ? '运动中' : '静止'}`;
    const c = document.getElementById('conn');
    c.textContent = s.error || (s.port || 'ok');
    c.className = 'badge ' + (s.error ? 'error' : 'on');
    document.getElementById('port').textContent = s.port || '…';
    document.getElementById('trip').style.display = s.tripped ? 'block' : 'none';
  } catch (e) {}
}
const bar = document.getElementById('bar');
let dragging = false, lastDragSend = 0;
function barPos(e) {
  const r = bar.getBoundingClientRect();
  const x = Math.max(0, Math.min(r.width, e.clientX - r.left));
  return Math.round(x / r.width * 4095);
}
async function dragSend(e, final) {
  const now = Date.now();
  if (!final && now - lastDragSend < 120) return;
  lastDragSend = now;
  const pos = barPos(e);
  const t = document.getElementById('tgt');
  t.style.display = 'block'; t.style.left = (pos / 4095 * 100) + '%';
  const r = await api('/api/move', {pos});
  if (!r.ok) toast('失败: ' + r.error, true);
}
bar.addEventListener('pointerdown', e => {
  dragging = true; bar.setPointerCapture(e.pointerId); dragSend(e, true);
});
bar.addEventListener('pointermove', e => { if (dragging) dragSend(e, false); });
bar.addEventListener('pointerup', e => {
  dragging = false; dragSend(e, true);
  setTimeout(() => document.getElementById('tgt').style.display = 'none', 800);
});
async function init() {
  CONF = await api('/api/config');
  fill();
  for (const k of ['open_pos','grip_pos','speed','min_limit','max_limit','max_load'])
    document.getElementById(k).addEventListener('change', saveConf);
  refresh();
  setInterval(refresh, 400);
  setInterval(() => document.getElementById('clock').textContent = new Date().toLocaleTimeString(), 1000);
}
init();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path == '/' or self.path.startswith('/index'):
            body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == '/api/status':
            self._json({'ok': True, **_state})
        elif self.path == '/api/config':
            self._json(_conf)
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)

    def do_POST(self):
        try:
            body = self._body()
        except Exception:
            return self._json({'ok': False, 'error': 'bad json'}, 400)
        if self.path == '/api/move':
            err = do_move(body.get('pos', 0), raw=bool(body.get('raw')))
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/macro':
            action = body.get('action')
            if action == 'grip':
                err = do_move(_conf['grip_pos'])
            elif action == 'open':
                err = do_move(_conf['open_pos'])
            else:
                err = f'unknown macro {action}'
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/torque':
            err = do_torque(bool(body.get('on')))
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/config':
            for k in DEFAULT_CONF:
                if k in body:
                    _conf[k] = body[k]
            save_conf()
            self._json({'ok': True})
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)


def main():
    load_conf()
    threading.Thread(target=poller, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', 8081), Handler)
    print('serving on 0.0.0.0:8081', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
