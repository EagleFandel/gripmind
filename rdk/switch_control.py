#!/usr/bin/env python3
"""RDK X5 web control for LibreZoo voloo DC switches: pump + NO solenoid valve.

Valve is normally-open and plumbed in series on the intake (pump -> valve ->
glove): unpowered = air path open, energized = sealed. Grip = valve unpowered
(open) + pump on; hold = pump off + valve energized; deflate = valve unpowered,
air leaks back through the pump. Slow inflate/deflate via low-frequency
software PWM (~1 Hz). Serves a single-page UI on 0.0.0.0:8080.
Backend shells out to the native `voloo` CLI (--json).
Config persists to switch_config.json next to this file.
"""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(BASE, 'switch_config.json')
VOLOO = os.environ.get('VOLOO_BIN', '/root/bin/voloo')

DEFAULT_CONF = {
    'channels': {
        'pump':  {'label': '气泵',   'uid': '', 'invert': False},
        'valve': {'label': '电磁阀', 'uid': '', 'invert': False},
    },
    'inflate_s': 3.0,
    'deflate_s': 3.0,
    'pwm_duty': 0.4,
    'pwm_period': 1.0,
}

_conf = None
_cache = {'devices': [], 'ts': 0.0, 'error': None}
_state = {'pump': 'unknown', 'valve': 'unknown'}
_in_deadline = 0.0
_pwm = {}          # ch -> {'duty','period','until'}
_pwm_last = {}     # ch -> last output bool
_pwm_lock = threading.Lock()


def load_conf():
    global _conf
    try:
        with open(CONF_PATH, encoding='utf-8') as fh:
            saved = json.load(fh)
    except Exception:
        saved = {}
    _conf = json.loads(json.dumps(DEFAULT_CONF))
    for ch in _conf['channels']:
        old = saved.get('channels', {}).get(ch, {})
        for k in ('uid', 'invert'):
            if k in old:
                _conf['channels'][ch][k] = old[k]
    for k in ('inflate_s', 'deflate_s', 'pwm_duty', 'pwm_period'):
        if saved.get(k) is not None:
            _conf[k] = saved[k]
    return _conf


def save_conf():
    with open(CONF_PATH, 'w', encoding='utf-8') as fh:
        json.dump(_conf, fh, ensure_ascii=False, indent=2)


def run_voloo(*args, timeout=8):
    try:
        r = subprocess.run([VOLOO, '--json', *args],
                           capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return None, str(e)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return None, (r.stdout + r.stderr).strip()[:300] or 'no output'
    if isinstance(data, dict) and data.get('error'):
        return None, data['error'].get('message', 'voloo error')
    return data, None


def poller():
    while True:
        data, err = run_voloo('ls', timeout=5)
        if data is not None:
            _cache['devices'] = data
            _cache['error'] = None
            _cache['ts'] = time.time()
            for ch in _conf['channels']:
                uid = _conf['channels'][ch].get('uid')
                dev = next((d for d in data if d.get('uid') == uid), None)
                if dev:
                    _state[ch] = dev.get('status', {}).get('power_state', 'unknown').lower()
        else:
            _cache['error'] = err
        if not _conf['channels']['pump'].get('uid') and len(_cache['devices']) >= 2:
            _conf['channels']['pump']['uid'] = _cache['devices'][0]['uid']
            _conf['channels']['valve']['uid'] = _cache['devices'][1]['uid']
            save_conf()
        time.sleep(0.5)


def raw_cmd(ch, on):
    """Direct switch command, no bookkeeping. Returns error str or None."""
    c = _conf['channels'][ch]
    uid = c.get('uid')
    if not uid:
        return f'{c["label"]} 未绑定设备'
    if c.get('invert'):
        on = not on
    _, err = run_voloo('on' if on else 'off', uid)
    if err:
        return f'{c["label"]} 失败: {err}'
    _state[ch] = 'on' if on else 'off'
    return None


def stop_pwm(ch=None):
    with _pwm_lock:
        if ch:
            _pwm.pop(ch, None)
        else:
            _pwm.clear()


def identify_pulse(uid, seconds=0.6):
    """Pulse one online switch briefly, always leaving every output off."""
    global _in_deadline
    online = [d for d in _cache['devices'] if d.get('online')]
    if not any(d.get('uid') == uid for d in online):
        return '设备离线或不存在，未发送脉冲'
    _in_deadline = 0.0
    stop_pwm()
    for dev in online:
        _, err = run_voloo('off', dev['uid'])
        if err:
            return f'预关闭 {dev["uid"]} 失败: {err}'
    on_err = off_err = None
    try:
        _, on_err = run_voloo('on', uid)
        if not on_err:
            time.sleep(max(0.2, min(1.0, float(seconds))))
    finally:
        _, off_err = run_voloo('off', uid)
    for ch, conf in _conf['channels'].items():
        if conf.get('uid') == uid:
            _state[ch] = 'off'
    return on_err or off_err


def cmd_channel(ch, on):
    """Manual jog: cancels automatic motion on that channel first."""
    global _in_deadline
    _in_deadline = 0.0
    stop_pwm(ch)
    return raw_cmd(ch, on)


def valve_close():
    return raw_cmd('valve', True)     # 通电 = 封住气路（保持用）


def valve_open():
    return raw_cmd('valve', False)    # 断电 = 打开气路（充气/泄气都走这里）


def do_macro(action):
    global _in_deadline
    if action in ('grip', 'grip_slow'):
        stop_pwm()
        err = valve_open()              # 阀断电=通，泵才能把气打进去
        if err:
            return err
        _in_deadline = time.time() + float(_conf['inflate_s'])
        if action == 'grip':
            return raw_cmd('pump', True)
        with _pwm_lock:
            _pwm['pump'] = {'duty': float(_conf['pwm_duty']),
                            'period': float(_conf['pwm_period']),
                            'until': _in_deadline}
        _pwm_last.pop('pump', None)
        return None
    if action == 'hold':
        _in_deadline = 0.0
        stop_pwm('pump')
        err = raw_cmd('pump', False)
        if err:
            return err
        return valve_close()            # 通电封住，保持气压
    if action == 'release':
        _in_deadline = 0.0
        stop_pwm()
        err = raw_cmd('pump', False)
        if err:
            return err
        with _pwm_lock:
            # duty = 封住占比（通电时间），越小泄得越快；结束后阀全开泄净
            _pwm['valve'] = {'duty': float(_conf['pwm_duty']),
                             'period': float(_conf['pwm_period']),
                             'until': time.time() + float(_conf['deflate_s'])}
        _pwm_last.pop('valve', None)
        return None
    if action == 'estop':
        _in_deadline = 0.0
        stop_pwm()
        errs = []
        e = raw_cmd('pump', False)
        if e:
            errs.append(e)
        e = valve_open()                # 泄压
        if e:
            errs.append(e)
        return '; '.join(errs) if errs else None
    return f'unknown macro {action}'


def engine():
    """Deadlines + PWM ticking."""
    global _in_deadline
    while True:
        now = time.time()
        if _in_deadline and now >= _in_deadline:
            _in_deadline = 0.0
            with _pwm_lock:
                _pwm.pop('pump', None)
            raw_cmd('pump', False)
            valve_close()               # 充完自动封住，进入保持
        with _pwm_lock:
            items = list(_pwm.items())
        for ch, cfg in items:
            if cfg['until'] and now >= cfg['until']:
                stop_pwm(ch)
                raw_cmd(ch, False if ch == 'pump' else False)
                continue
            period = max(0.2, cfg['period'])
            phase = (now % period) / period
            want = phase < cfg['duty']
            if _pwm_last.get(ch) != want:
                if not raw_cmd(ch, want):
                    _pwm_last[ch] = want
        time.sleep(0.05)


PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>抓握气动控制</title>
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
  .big { flex:1; min-width:100px; padding:20px 6px; font-size:19px; color:#fff; }
  .grip { background:var(--ok); } .slow { background:#6a8f3c; }
  .hold { background:#7a6c3f; } .release { background:#1565c0; } .rslow { background:#4a7f9e; }
  .estop { background:var(--bad); }
  .small { padding:8px 14px; font-size:14px; background:#eceadf; color:#333; }
  .small:hover { background:#e0ddcf; }
  .on { background:var(--ok); color:#fff; } .off { background:#8a8578; color:#fff; }
  .badge { display:inline-block; padding:2px 10px; border-radius:12px; font-size:13px; background:#eceadf; }
  .badge.on { background:var(--ok); color:#fff; } .badge.off { background:#8a8578; color:#fff; }
  .badge.unknown, .badge.error { background:var(--warn); color:#fff; }
  label { font-size:13px; color:#555; display:block; margin:8px 0 2px; }
  input, select { font-family:ui-monospace,monospace; font-size:13px; padding:6px 8px; border:1px solid #c9c4b2; border-radius:6px; background:#fbfaf5; width:100%; }
  input.num { width:70px; }
  input[type=range] { width:180px; }
  .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  .bar { height:10px; background:#e4e0d0; border-radius:5px; overflow:hidden; margin-top:10px; }
  .bar > div { height:100%; width:0%; transition:width .2s linear; background:var(--ok); }
  #toast { position:fixed; left:50%; bottom:18px; transform:translateX(-50%); background:#333; color:#fff; padding:8px 16px; border-radius:8px; font-size:14px; opacity:0; transition:opacity .3s; pointer-events:none; max-width:90vw; }
  .hint { font-size:12px; color:#8a8578; margin-top:6px; }
  .kv { font-family:ui-monospace,monospace; font-size:12px; color:#555; margin-top:6px; }
</style>
</head>
<body>
<main>
  <h1>抓握气动控制 <span class="badge unknown" id="ports">…</span></h1>
  <div class="sub">RDK X5 · voloo ×2（气泵 + 电磁阀）· <span id="clock"></span></div>

  <div class="card">
    <h2>动作</h2>
    <div class="row">
      <button class="big grip" onclick="macro('grip')">充气</button>
      <button class="big slow" onclick="macro('grip_slow')">慢充</button>
      <button class="big hold" onclick="macro('hold')">保持</button>
      <button class="big release" onclick="macro('release')">放气</button>
      <button class="big estop" onclick="macro('estop')">急停</button>
    </div>
    <div class="row" style="margin-top:12px">
      <span>充气 <input class="num" id="inflates" type="number" step="0.5" min="0.5"> 秒</span>
      <span>放气 <input class="num" id="deflates" type="number" step="0.5" min="0.5"> 秒</span>
      <span>点放占空比 <input type="range" id="duty" min="10" max="90" step="5"> <span id="dutyv"></span>%</span>
      <button class="small" onclick="saveTiming()">保存</button>
    </div>
    <div class="bar"><div id="inflbar"></div></div>
    <div class="hint">阀串在进气路（断电=通，通电=封）。充气：阀开 + 泵充，到时间自动停泵并封住保持；放气：阀 PWM 点放，气从泵回路泄出（占空比=封住时间占比，调小泄得更快），结束后阀全开泄净；急停：泵停 + 阀开。</div>
  </div>

  <div class="card">
    <h2>通道</h2>
    <div class="grid2" id="channels"></div>
    <div class="hint">先点各通道「开」确认哪台是泵哪台是阀，绑错用下拉框换。阀「开」= 通电封住气路（保持用），阀「关」= 断电通气。</div>
  </div>
</main>
<div id="toast"></div>
<script>
let CONF = null;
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
  refresh();
}
async function cmd(ch, on) {
  const r = await api('/api/cmd', {ch, on});
  toast(r.ok ? '已发送' : ('失败: ' + r.error), !r.ok);
  refresh();
}
async function saveTiming() {
  CONF.inflate_s = parseFloat(document.getElementById('inflates').value) || 3;
  CONF.deflate_s = parseFloat(document.getElementById('deflates').value) || 3;
  CONF.pwm_duty = parseInt(document.getElementById('duty').value) / 100;
  const r = await api('/api/config', CONF);
  toast(r.ok ? '已保存' : ('失败: ' + r.error), !r.ok);
}
async function saveChannel(ch) {
  CONF.channels[ch].uid = document.getElementById(ch+'-uid').value;
  const r = await api('/api/config', CONF);
  toast(r.ok ? '绑定已保存' : ('失败: ' + r.error), !r.ok);
}
async function setName(uid) {
  const nick = document.getElementById('nick-'+uid).value;
  const r = await api('/api/name', {uid, nickname: nick});
  toast(r.ok ? '昵称已保存' : ('失败: ' + r.error), !r.ok);
  refresh();
}
function render() {
  const chs = document.getElementById('channels');
  chs.innerHTML = '';
  const devs = (window.STATUS && window.STATUS.devices) || [];
  for (const [key, c] of Object.entries(CONF.channels)) {
    const st = (window.STATUS && window.STATUS.state[key]) || 'unknown';
    const opts = ['<option value="">（选择设备）</option>'].concat(devs.map(d =>
      `<option value="${d.uid}" ${d.uid===c.uid?'selected':''}>${d.uid}${d.nickname?' ('+d.nickname+')':''} ${d.port}</option>`)).join('');
    const dev = devs.find(d => d.uid === c.uid);
    const kv = dev ? `VIN ${(dev.vin_mv/1000).toFixed(2)}V · VOUT ${(dev.vout_mv/1000).toFixed(2)}V · ${dev.power_state}` : '离线';
    chs.innerHTML += `<div style="border:1px solid #e0dccb;border-radius:8px;padding:12px">
      <b>${c.label}</b> <span class="badge ${st==='on'?'on':st==='off'?'off':'unknown'}" id="badge-${key}">${st}</span>
      <div class="kv" id="kv-${key}">${kv}</div>
      <label>绑定设备</label><select id="${key}-uid">${opts}</select>
      <div class="row" style="margin-top:8px">
        <button class="small on" onclick="cmd('${key}',true)">开</button>
        <button class="small off" onclick="cmd('${key}',false)">关</button>
        <button class="small" onclick="saveChannel('${key}')">保存绑定</button>
      </div>
      ${dev ? `<div class="row" style="margin-top:8px">
        <input id="nick-${dev.uid}" placeholder="昵称" value="${dev.nickname||''}" style="width:100px">
        <button class="small" onclick="setName('${dev.uid}')">写入昵称</button>
      </div>` : ''}
    </div>`;
  }
  document.getElementById('inflates').value = CONF.inflate_s;
  document.getElementById('deflates').value = CONF.deflate_s;
  document.getElementById('duty').value = Math.round(CONF.pwm_duty * 100);
  document.getElementById('dutyv').textContent = Math.round(CONF.pwm_duty * 100);
}
document.getElementById('duty').addEventListener('input',
  e => document.getElementById('dutyv').textContent = e.target.value);
async function refresh() {
  try {
    window.STATUS = await api('/api/status');
    document.getElementById('ports').textContent =
      window.STATUS.devices.map(d => d.uid.slice(0,5)+'…').join(' ') || '无设备';
    document.getElementById('ports').className = 'badge ' + (window.STATUS.devices.length ? 'on' : 'error');
    for (const [key] of Object.entries(CONF.channels)) {
      const b = document.getElementById('badge-'+key);
      if (b) { const st = window.STATUS.state[key]; b.textContent = st;
        b.className = 'badge ' + (st==='on'?'on':st==='off'?'off':'unknown'); }
      const dev = window.STATUS.devices.find(d => d.uid === CONF.channels[key].uid);
      const k = document.getElementById('kv-'+key);
      if (k && dev) k.textContent = `VIN ${(dev.vin_mv/1000).toFixed(2)}V · VOUT ${(dev.vout_mv/1000).toFixed(2)}V · ${dev.power_state}`;
    }
    const ir = window.STATUS.in_remaining;
    document.getElementById('inflbar').style.width =
      ir > 0 ? Math.min(100, ir / CONF.inflate_s * 100) + '%' : '0%';
  } catch (e) {}
}
async function init() {
  CONF = await api('/api/config');
  render();
  refresh();
  setInterval(refresh, 500);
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
            now = time.time()
            devs = [{
                'uid': d.get('uid'), 'nickname': d.get('nickname', ''),
                'port': d.get('port'), 'online': d.get('online'),
                'power_state': d.get('status', {}).get('power_state'),
                'vin_mv': d.get('status', {}).get('vin_mv'),
                'vout_mv': d.get('status', {}).get('vout_mv'),
                'faults': d.get('faults', []),
            } for d in _cache['devices']]
            self._json({'ok': True, 'devices': devs, 'state': _state,
                        'poll_error': _cache['error'],
                        'in_remaining': round(max(0.0, _in_deadline - now), 1) if _in_deadline else 0.0})
        elif self.path == '/api/config':
            self._json(_conf)
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)

    def do_POST(self):
        try:
            body = self._body()
        except Exception:
            return self._json({'ok': False, 'error': 'bad json'}, 400)
        if self.path == '/api/cmd':
            ch, on = body.get('ch'), bool(body.get('on'))
            if ch not in _conf['channels']:
                return self._json({'ok': False, 'error': 'bad channel'})
            err = cmd_channel(ch, on)
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/macro':
            err = do_macro(body.get('action'))
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/identify':
            err = identify_pulse(str(body.get('uid', '')))
            self._json({'ok': not err, 'error': err})
        elif self.path == '/api/config':
            for k in ('channels', 'inflate_s', 'deflate_s', 'pwm_duty', 'pwm_period'):
                if k in body:
                    _conf[k] = body[k]
            save_conf()
            self._json({'ok': True})
        elif self.path == '/api/name':
            uid = body.get('uid')
            nick = str(body.get('nickname', ''))[:32]
            if not uid:
                return self._json({'ok': False, 'error': 'no uid'})
            _, err = run_voloo('name', uid, nick)
            self._json({'ok': not err, 'error': err})
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)


def main():
    load_conf()
    threading.Thread(target=poller, daemon=True).start()
    threading.Thread(target=engine, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', 8080), Handler)
    print('serving on 0.0.0.0:8080', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
