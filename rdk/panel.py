#!/usr/bin/env python3
"""Unified demo panel on RDK X5: FMG intent + servo + pneumatic in one page.

Thin aggregator: holds no hardware, proxies to the three services
  :8080 pneumatic (switch_control.py)
  :8081 servo     (servo_control.py)
  :8082 FMG bridge (fmg_bridge.py)
Serves on 0.0.0.0:8083. If this panel dies, the underlying services keep
running; use their own pages directly as fallback.
"""
import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))

PORTS = {8080: 'pneu', 8081: 'servo', 8082: 'fmg'}


def fetch(port, path, body=None, timeout=1.0):
    url = f'http://127.0.0.1:{port}{path}'
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers={'Content-Type': 'application/json'})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GripMind 总控</title>
<style>
  /* warm look, the same as the FMG user page: paper, ink, clay = grip / close, sage = open */
  :root { --bg:#F5EFE6; --card:#FFFCF7; --line:#E7DCCC; --ink:#2E2621; --mute:#7C6E63;
          --clay:#C2593F; --sage:#4E7D66; --honey:#D9A441; --bad:#9E2B22; --ok:#4E7D66; --warn:#B57A1E;
          --serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"TsangerJinKai02","Source Han Serif SC","Songti SC",serif; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font-family:system-ui,-apple-system,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif; }
  main { max-width:760px; margin:0 auto; padding:24px 16px 60px; }
  h1 { font-family:var(--serif); font-size:28px; font-weight:600; margin:8px 0 4px; }
  .sub { color:var(--mute); font-size:13px; margin-bottom:18px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; margin-bottom:16px; box-shadow:0 1px 2px rgba(80,50,20,.05); }
  .card h2 { margin:0 0 12px; font-family:var(--serif); font-size:20px; font-weight:600; }
  .row { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
  button { font-family:inherit; cursor:pointer; border:none; border-radius:10px; transition:filter .15s; }
  button:hover { filter:brightness(1.08); }
  .big { flex:1; min-width:100px; padding:18px 6px; font-size:18px; font-weight:600; color:#fff; }
  .grip { background:var(--clay); } .open { background:var(--sage); } .estop { background:var(--bad); }
  .slow { background:#C98A4B; } .hold { background:#8A7457; } .torque { background:#A89C8C; }
  .small { padding:8px 14px; font-size:14px; background:var(--card); color:var(--ink); border:1px solid var(--line); }
  .small:hover { border-color:var(--mute); filter:none; }
  .badge { display:inline-block; padding:3px 11px; border-radius:999px; font-size:13px; background:#F1EADF; }
  .badge.on { background:var(--sage); color:#fff; } .badge.error { background:var(--warn); color:#fff; }
  .kv { font-family:ui-monospace,monospace; font-size:12px; color:var(--mute); }
  .hint { font-size:12px; color:var(--mute); margin-top:6px; }
  select { font-family:inherit; font-size:14px; padding:7px 10px; border:1px solid var(--line); border-radius:10px; background:var(--card); color:var(--ink); }
  .chbar { display:flex; align-items:center; gap:8px; margin:3px 0; font-family:ui-monospace,monospace; font-size:11px; }
  .chbar .n { width:28px; color:var(--mute); }
  .chbar .track { flex:1; height:10px; background:#F1EADF; border-radius:5px; overflow:hidden; }
  .chbar .fill { height:100%; background:#C98A4B; transition:width .15s linear; }
  .chbar .v { width:60px; text-align:right; color:var(--mute); }
  .posbig { font-size:48px; font-family:var(--serif); font-weight:600; font-variant-numeric:tabular-nums; line-height:1.1; }
  .bar { height:12px; background:#F1EADF; border-radius:6px; position:relative; margin-top:8px; }
  .bar .dot { position:absolute; top:-3px; width:7px; height:18px; border-radius:4px; background:var(--ink); transition:left .15s linear; }
  .barfill { height:8px; background:#F1EADF; border-radius:4px; overflow:hidden; margin-top:8px; }
  .barfill > div { height:100%; width:0%; background:var(--clay); transition:width .2s linear; }
  .log { font-family:ui-monospace,monospace; font-size:12px; max-height:110px; overflow-y:auto; margin-top:6px; }
  .log div { padding:1px 0; border-bottom:1px dashed var(--line); }
  #trip { display:none; background:#F8E3DE; border:1px solid var(--bad); color:var(--bad); border-radius:10px; padding:8px 12px; margin-bottom:10px; font-size:13px; }
  #toast { position:fixed; left:50%; bottom:18px; transform:translateX(-50%); background:var(--ink); color:#FFF8EE; padding:8px 16px; border-radius:10px; font-size:14px; opacity:0; transition:opacity .3s; pointer-events:none; max-width:90vw; }
  .links { text-align:center; margin-top:10px; font-size:13px; }
  .links a { color:var(--ink); margin:0 8px; }
  .devwrap { max-width:1440px; margin:0 auto 40px; padding:0 16px; }
  .devwrap h2 { font-family:var(--serif); font-weight:600; font-size:22px; margin:10px 0 4px; }
  .devwrap iframe { display:block; width:100%; height:1600px; border:1px solid var(--line); border-radius:14px; background:var(--bg); }
</style>
</head>
<body>
<main>
  <h1>GripMind 总控</h1>
  <div class="sub">
    <span class="badge" id="b-fmg">FMG …</span>
    <span class="badge" id="b-servo">舵机 …</span>
    <span class="badge" id="b-pneu">气动 …</span>
    · <span id="clock"></span>
  </div>

  <div class="card">
    <h2>FMG 臂环 → 意图</h2>
    <div class="kv" id="linkinfo">—</div>
    <div id="channels" style="margin-top:8px"></div>
    <div class="row" style="margin-top:12px">
      <select id="backend" onchange="saveBackend()">
        <option value="servo">意图驱动：舵机外骨骼</option>
        <option value="pneumatic">意图驱动：气动软体手套</option>
        <option value="both">意图驱动：两路</option>
        <option value="off">意图不转发</option>
      </select>
      <button class="small" onclick="intent('grip')">模拟 握紧</button>
      <button class="small" onclick="intent('release')">模拟 张开</button>
      <button class="small" onclick="document.getElementById('l3').click()">检测/校准页 ↗</button>
    </div>
    <div class="log" id="log"></div>
  </div>

  <div class="card">
    <h2>舵机外骨骼</h2>
    <div id="trip">过载保护触发：已自动松力矩。任意移动操作可重新使能。</div>
    <div class="row">
      <span class="posbig" id="pos">—</span>
      <span class="kv" id="servokv" style="flex:1">—</span>
    </div>
    <div class="bar"><div class="dot" id="dot"></div></div>
    <div class="row" style="margin-top:12px">
      <button class="big open" onclick="servoMacro('open')">张开</button>
      <button class="big grip" onclick="servoMacro('grip')">握紧</button>
      <button class="big torque" onclick="servoTorque()">松力矩</button>
    </div>
    <div class="row" style="margin-top:10px">
      <button class="small" onclick="jog(-100)">−100</button>
      <button class="small" onclick="jog(-25)">−25</button>
      <button class="small" onclick="jog(25)">+25</button>
      <button class="small" onclick="jog(100)">+100</button>
    </div>
  </div>

  <div class="card">
    <h2>气动软体手套</h2>
    <div class="kv" id="pneukv">—</div>
    <div class="barfill"><div id="inflbar"></div></div>
    <div class="row" style="margin-top:12px">
      <button class="big grip" onclick="pneu('grip')">充气</button>
      <button class="big slow" onclick="pneu('grip_slow')">慢充</button>
      <button class="big hold" onclick="pneu('hold')">保持</button>
      <button class="big open" onclick="pneu('release')">放气</button>
      <button class="big estop" onclick="pneu('estop')">急停</button>
    </div>
  </div>

  <div class="links">
    <a href="/">← 返回演示页</a>　独立页面：<a id="l0" target="_blank">气动 :8080</a><a id="l1" target="_blank">舵机 :8081</a><a id="l2" target="_blank">FMG 桥接 :8082</a><a id="l3" target="_blank">FMG 检测/校准 ↗</a>
  </div>
</main>
<section class="devwrap">
  <h2>FMG 检测开发</h2>
  <div class="hint" style="margin:0 0 8px">全部测试、实时波形、带标签录制、训练、调试开关（来自 FMG 桥接 :8082/dev，与用户页 :8082/live 共用同一个检测器）。</div>
  <iframe id="fmgdev" title="FMG dev"></iframe>
</section>
<div id="toast"></div>
<script>
let S = null;
function toast(msg, bad) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.style.background = bad ? '#9E2B22' : '#2E2621'; t.style.opacity = 1;
  setTimeout(() => t.style.opacity = 0, 2500);
}
async function proxy(port, path, body) {
  const r = await fetch(`/proxy/${port}${path}`, body != null
    ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}
    : {});
  return r.json();
}
async function intent(cmd) {
  const r = await proxy(8082, '/api/intent', {cmd});
  toast(r.ok ? (r.results || []).join('；') : ('失败: ' + r.error), !r.ok);
}
async function saveBackend() {
  const r = await proxy(8082, '/api/config', {backend: document.getElementById('backend').value});
  toast(r.ok ? '已保存' : ('失败: ' + r.error), !r.ok);
}
async function servoMacro(a) {
  const r = await proxy(8081, '/api/macro', {action: a});
  toast(r.ok ? '已执行' : ('失败: ' + r.error), !r.ok);
}
async function servoTorque() {
  const r = await proxy(8081, '/api/torque', {on: false});
  toast(r.ok ? '已松力矩' : ('失败: ' + r.error), !r.ok);
}
async function jog(d) {
  if (!S || !S.servo || S.servo.pos == null) return toast('舵机无位置读数', true);
  const r = await proxy(8081, '/api/move', {pos: S.servo.pos + d, raw: true});
  if (!r.ok) toast('失败: ' + r.error, true);
}
async function pneu(a) {
  const r = await proxy(8080, '/api/macro', {action: a});
  toast(r.ok ? '已执行' : ('失败: ' + r.error), !r.ok);
}
function badge(id, text, on) {
  const b = document.getElementById(id);
  b.textContent = text; b.className = 'badge ' + (on ? 'on' : 'error');
}
async function refresh() {
  try {
    S = await (await fetch('/api/status')).json();
    // FMG
    const f = S.fmg;
    if (f) {
      badge('b-fmg', f.source ? (f.source === 'usb' ? 'FMG USB' : 'FMG BLE') : 'FMG 未连', !!f.source);
      document.getElementById('linkinfo').textContent =
        `${f.fps} 帧/秒 · 丢帧 ${f.lost} · 坏帧 ${f.bad}` + (f.error ? ` · ${f.error}` : '');
      document.getElementById('channels').innerHTML = (f.mv || []).map((v, i) =>
        `<div class="chbar"><span class="n">ch${i+1}</span><div class="track"><div class="fill" style="width:${Math.min(100, v/33)}%"></div></div><span class="v">${v} mV</span></div>`).join('');
      document.getElementById('backend').value = f.backend;
      document.getElementById('log').innerHTML = (f.log || []).slice(0, 6).map(e =>
        `<div>${e.t} <b>${e.cmd}</b> → ${e.results.join('；')}</div>`).join('');
    } else badge('b-fmg', 'FMG 服务离线', false);
    // servo
    const sv = S.servo;
    if (sv) {
      const online = sv.pos != null;
      badge('b-servo', online ? `舵机 ${sv.volt?.toFixed(1)}V` : '舵机未连', online);
      document.getElementById('pos').textContent = sv.pos == null ? '—' : sv.pos;
      document.getElementById('dot').style.left = sv.pos == null ? '0%' : (sv.pos / 4095 * 100) + '%';
      const ld = sv.load == null ? '—' : ((sv.load_dir < 0 ? '−' : '') + sv.load);
      document.getElementById('servokv').textContent =
        `负载 ${ld} · 温度 ${sv.temp ?? '—'}°C · ${sv.moving ? '运动中' : '静止'}` + (sv.error ? ` · ${sv.error}` : '');
      document.getElementById('trip').style.display = sv.tripped ? 'block' : 'none';
    } else badge('b-servo', '舵机服务离线', false);
    // pneumatic
    const p = S.pneu;
    if (p) {
      const n = (p.devices || []).length;
      badge('b-pneu', n >= 2 ? '气动在线' : '气动设备缺', n >= 2);
      document.getElementById('pneukv').textContent =
        `气泵 ${p.state?.pump ?? '—'} · 电磁阀 ${p.state?.valve ?? '—'}` + (p.in_remaining > 0 ? ` · 充气剩 ${p.in_remaining}s` : '');
      document.getElementById('inflbar').style.width = p.in_remaining > 0 ? Math.min(100, p.in_remaining / 3 * 100) + '%' : '0%';
    } else badge('b-pneu', '气动服务离线', false);
  } catch (e) {}
}
for (const [id, port] of [['l0', 8080], ['l1', 8081], ['l2', 8082]])
  document.getElementById(id).href = location.protocol + '//' + location.hostname + ':' + port;
document.getElementById('l3').href = location.protocol + '//' + location.hostname + ':8082/live';
/* FMG dev tools, served by the bridge so they share the detector with the user page (same origin, :8082) */
document.getElementById('fmgdev').src = location.protocol + '//' + location.hostname + ':8082/dev?embed=1';
addEventListener('message', e => {
  if (e.origin.endsWith(':8082') && e.data && e.data.fmgDevHeight)
    document.getElementById('fmgdev').style.height = (e.data.fmgDevHeight + 4) + 'px';
});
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
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/' or path.startswith('/index'):
            show = os.path.join(BASE, 'showcase.html')
            if os.path.isfile(show):
                with open(show, 'rb') as fh:
                    body = fh.read()
            else:
                body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path.rstrip('/') in ('/console', '/console.html'):
            body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == '/api/status':
            out = {'ok': True}
            for port, key in PORTS.items():
                try:
                    out[key] = fetch(port, '/api/status', timeout=0.8)
                except Exception:
                    out[key] = None
            self._json(out)
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)

    def do_POST(self):
        parts = self.path.split('/', 3)
        if len(parts) == 4 and parts[1] == 'proxy':
            try:
                port = int(parts[2])
            except ValueError:
                port = 0
            if port in PORTS and parts[3].startswith('api/'):
                try:
                    body = self._body()
                except Exception:
                    return self._json({'ok': False, 'error': 'bad json'}, 400)
                try:
                    r = fetch(port, '/' + parts[3], body=body, timeout=3)
                    return self._json(r)
                except Exception as e:
                    return self._json({'ok': False, 'error': f'{e.__class__.__name__}: {e}'})
        self._json({'ok': False, 'error': 'not found'}, 404)


def main():
    srv = ThreadingHTTPServer(('0.0.0.0', 8083), Handler)
    print('serving on 0.0.0.0:8083', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
