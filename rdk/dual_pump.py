#!/usr/bin/env python3
"""Dual-pump pneumatic test bench on :8084 — independent of switch_control.py.

Wiring (no solenoid valve in this bench):
  voloo switch A -> 528 intake pump(s), thick wires
  voloo switch B -> 370 exhaust pump (active deflation)
  voloo switch C -> spare, unused

Without a valve, HOLD is leaky by design; deflate = exhaust pump on.
Inflate uses the exhaust port as the leak path only if left open, so the
bench always drives one pump at a time and stops both on estop.

The point of this bench is the thick-wire power test: every macro records
VIN/VOUT from both switches, so we can see the voltage sag under load.
"""
import json
import os
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
CONF_PATH = os.path.join(BASE, 'dual_config.json')
VOLOO = os.environ.get('VOLOO_BIN', '/root/bin/voloo')

DEFAULT_CONF = {
    'intake_uid': '',     # switch feeding the 528 pump(s)
    'exhaust_uid': '',    # switch feeding the 370 pump
    'inflate_s': 4.0,
    'deflate_s': 4.0,
    'max_run_s': 12.0,    # hard ceiling: any pump run stops here
    'min_vout_mv': 3200,  # brownout guard: stop pumps below this
}

_conf = None
_cache = {'devices': [], 'ts': 0.0, 'error': None}
_state = {'intake': 'off', 'exhaust': 'off', 'action': 'idle'}
_log = deque(maxlen=30)
_volt = deque(maxlen=600)     # (t, intake vout, exhaust vout) @2Hz
_run = {'until': 0.0, 'ch': None}
_lock = threading.Lock()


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


def dev(uid):
    return next((d for d in _cache['devices'] if d.get('uid') == uid), None)


def volts():
    """(intake vin/vout, exhaust vin/vout) in mV, 0 when unbound."""
    out = []
    for key in ('intake_uid', 'exhaust_uid'):
        d = dev(_conf[key])
        st = (d or {}).get('status', {})
        out.append((st.get('vin_mv', 0), st.get('vout_mv', 0)))
    return out


def set_ch(ch, on):
    uid = _conf[ch + '_uid']
    if not uid:
        return f'{ch} 未绑定开关'
    _, err = run_voloo('on' if on else 'off', uid)
    if err:
        return f'{ch} 失败: {err}'
    _state[ch] = 'on' if on else 'off'
    return None


def all_off():
    errs = []
    for ch in ('intake', 'exhaust'):
        if _conf[ch + '_uid']:
            e = set_ch(ch, False)
            if e:
                errs.append(e)
    _run['until'] = 0.0
    _run['ch'] = None
    _state['action'] = 'idle'
    return errs


def log(action, detail=''):
    v = volts()
    _log.appendleft({
        't': time.strftime('%H:%M:%S'), 'action': action, 'detail': detail,
        'vin': v[0][0], 'vout': v[0][1],
        'evin': v[1][0], 'evout': v[1][1]})


def macro(action):
    with _lock:
        all_off()
        if action == 'estop':
            log('estop')
            return ['已急停：双泵断电，阀关闭']
        if action in ('stop', 'hold'):
            # hold = both pumps off; valve off = closed, seals the glove
            _state['action'] = 'hold' if action == 'hold' else 'idle'
            log(action, '双泵停，阀关闭保压' if action == 'hold' else '')
            return ['保持中：双泵停，电磁阀关闭，气压保持' if action == 'hold' else '已停止']
        ch = {'grip': 'intake', 'deflate': 'exhaust'}.get(action)
        if not ch:
            return ['未知动作']
        err = set_ch(ch, True)
        if err:
            log(action, err)
            return [err]
        dur = _conf['inflate_s'] if ch == 'intake' else _conf['deflate_s']
        dur = min(dur, _conf['max_run_s'])
        _run['until'] = time.time() + dur
        _run['ch'] = ch
        _state['action'] = action
        valve_note = '阀开' if ch == 'intake' else '阀关'
        log(action, f'{dur:.1f}s {valve_note}')
        return [f'{action} {dur:.1f}s（{valve_note}），到时自动停']


def poller():
    while True:
        data, err = run_voloo('ls', timeout=5)
        if data is not None:
            _cache['devices'] = data
            _cache['error'] = None
            _cache['ts'] = time.time()
        else:
            _cache['error'] = err
        (ivin, ivout), (evin, evout) = volts()
        _volt.append((time.time(), ivin, ivout, evin, evout))
        # auto-stop at deadline + brownout guard
        if _run['until'] and time.time() >= _run['until']:
            all_off()
            log('auto-stop', '到时')
        if _run['until']:
            sag = min(v for v in (ivout, evout) if v > 0) if (ivout or evout) else 9999
            if sag and sag < _conf['min_vout_mv']:
                all_off()
                log('BROWNOUT', f'VOUT {sag}mV < {_conf["min_vout_mv"]}mV，已停泵')
        time.sleep(0.5)


PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>双气泵测试台</title>
<style>
:root{--bg:#f5f4ed;--ink:#1B365D;--ok:#2e7d32;--bad:#b3261e;--warn:#b26a00}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:#26251f;font-family:system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:860px;margin:0 auto;padding:20px 16px 60px}
h1{color:var(--ink);font-size:26px;margin:8px 0 2px}
.sub{color:#6b675c;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #ddd8c8;border-radius:10px;padding:16px;margin-bottom:14px}
.card h2{margin:0 0 12px;font-size:17px;color:var(--ink)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
button{font-family:inherit;cursor:pointer;border:none;border-radius:8px;font-size:18px;padding:16px 10px}
.big{flex:1;min-width:100px;color:#fff}
.in{background:var(--ok)} .out{background:#1565c0}
.stop{background:#555} .estop{background:var(--bad);font-size:22px;padding:20px 10px;flex:1;color:#fff}
.small{font-size:13px;padding:8px 12px;background:#eceadf;color:#333}
.kv{font-family:ui-monospace,monospace;font-size:13px;color:#555}
.vgrid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.vbox{border:1px solid #e4e0d0;border-radius:8px;padding:10px 12px}
.vbox h3{margin:0 0 6px;font-size:14px;color:var(--ink)}
.vnum{font-family:ui-monospace,monospace;font-size:26px;font-weight:600}
.vnum.sag{color:var(--bad)} .vnum.good{color:var(--ok)}
canvas{width:100%;height:180px;display:block;background:#fbfaf5;border:1px solid #e4e0d0;border-radius:6px}
.log{font-family:ui-monospace,monospace;font-size:12px;max-height:220px;overflow-y:auto}
.log div{padding:2px 0;border-bottom:1px dashed #e4e0d0}
select,input{font:inherit;font-size:13px;padding:6px 8px;border:1px solid #c9c4b2;border-radius:6px;background:#fbfaf5}
label{font-size:12px;color:#6b675c;display:block;margin-top:8px}
.badge{display:inline-block;padding:2px 10px;border-radius:12px;font-size:13px;background:#eceadf}
.badge.on{background:var(--ok);color:#fff}
.hint{font-size:12px;color:#8a8578;margin-top:6px}
#toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);background:#333;color:#fff;padding:8px 16px;border-radius:8px;font-size:14px;opacity:0;transition:opacity .3s;pointer-events:none;max-width:90vw}
</style>
</head>
<body>
<main>
  <h1>双气泵测试台 <span class="badge" id="act">待机</span></h1>
  <div class="sub">528 吸气 · 370 放气 · 无电磁阀方案 · :8084（独立服务，不影响 :8080 原版）</div>

  <div class="card">
    <h2>动作</h2>
    <div class="row">
      <button class="big in" onclick="macro('grip')">吸气（528）</button>
      <button class="big hold" onclick="macro('hold')" style="background:#b26a00;color:#fff">保持</button>
      <button class="big out" onclick="macro('deflate')">放气（370）</button>
      <button class="big stop" onclick="macro('stop')">停止</button>
    </div>
    <div class="row" style="margin-top:10px">
      <button class="estop" onclick="macro('estop')">急停 · 双泵断电</button>
    </div>
    <div class="hint">吸气/放气到设定秒数自动停；「保持」= 双泵停，无阀方案靠气密维持，观察手套能憋住几秒；VOUT 跌破保护电压立即停泵并记录。</div>
  </div>

  <div class="card">
    <h2>带载电压实测（粗线验证）</h2>
    <div class="vgrid">
      <div class="vbox"><h3>528 吸气通道</h3>
        <div><span class="vnum" id="ivout">—</span> <span class="kv">V 输出</span></div>
        <div class="kv" id="iinfo">—</div></div>
      <div class="vbox"><h3>370 放气通道</h3>
        <div><span class="vnum" id="evout">—</span> <span class="kv">V 输出</span></div>
        <div class="kv" id="einfo">—</div></div>
    </div>
    <div style="margin-top:12px"><canvas id="chart"></canvas></div>
    <div class="kv" style="margin-top:6px">蓝=528 输出电压 · 绿=370 输出电压 · 近 5 分钟。昨晚细线单泵掉到 3.26V，粗线目标 ≥4.5V。</div>
  </div>

  <div class="card">
    <h2>配置</h2>
    <div class="row">
      <div style="flex:1;min-width:200px"><label>528 吸气开关</label><select id="selIntake"></select></div>
      <div style="flex:1;min-width:200px"><label>370 放气开关</label><select id="selExhaust"></select></div>
    </div>
    <div class="row" style="margin-top:10px">
      <div><label>吸气秒数</label><input id="inflate_s" type="number" step="0.5" min="0.5" max="12" style="width:80px"></div>
      <div><label>放气秒数</label><input id="deflate_s" type="number" step="0.5" min="0.5" max="12" style="width:80px"></div>
      <div style="align-self:flex-end"><button class="small" onclick="saveConf()">保存配置</button></div>
    </div>
  </div>

  <div class="card">
    <h2>测试日志</h2>
    <div class="log" id="log"></div>
  </div>
</main>
<div id="toast"></div>
<script>
function toast(msg,bad){const t=document.getElementById('toast');t.textContent=msg;t.style.background=bad?'#b3261e':'#333';t.style.opacity=1;setTimeout(()=>t.style.opacity=0,2500)}
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});return r.json()}
async function macro(a){const r=await api('/api/macro',{action:a});toast((r.results||[]).join('；'),!r.ok);refresh()}
async function saveConf(){const r=await api('/api/config',{intake_uid:document.getElementById('selIntake').value,exhaust_uid:document.getElementById('selExhaust').value,inflate_s:+document.getElementById('inflate_s').value,deflate_s:+document.getElementById('deflate_s').value});toast(r.ok?'已保存':'失败',!r.ok)}
function fmtV(mv){return (mv/1000).toFixed(2)}
function drawChart(volt){
  const cv=document.getElementById('chart');const d=window.devicePixelRatio||1;
  const W=cv.clientWidth,H=cv.clientHeight;
  if(cv.width!==W*d){cv.width=W*d;cv.height=H*d}
  const g=cv.getContext('2d');g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,W,H);
  if(!volt.length)return;
  const t1=volt[volt.length-1][0],t0=t1-300;
  const X=t=>(t-t0)/300*W, Y=mv=>H-8-(mv/6000)*(H-24);
  g.strokeStyle='#e4e0d0';g.fillStyle='#8a8578';g.font='11px monospace';
  for(let mv=1000;mv<=5000;mv+=1000){const y=Y(mv);g.beginPath();g.moveTo(0,y);g.lineTo(W,y);g.stroke();g.fillText((mv/1000)+'V',4,y-2)}
  // brownout threshold line
  g.strokeStyle='#b3261e';g.setLineDash([4,4]);g.beginPath();g.moveTo(0,Y(3200));g.lineTo(W,Y(3200));g.stroke();g.setLineDash([]);
  const series=[[2,'#1565c0'],[4,'#2e7d32']];  // intake vout idx2, exhaust vout idx4
  for(const [idx,color] of series){
    g.strokeStyle=color;g.lineWidth=1.6;g.beginPath();let started=false;
    for(const row of volt){if(row[0]<t0)continue;const x=X(row[0]),y=Y(row[idx]);
      if(!started){g.moveTo(x,y);started=true}else g.lineTo(x,y)}
    g.stroke();
  }
}
async function refresh(){
  try{
    const s=await api('/api/status');
    document.getElementById('act').textContent=s.action==='idle'?'待机':s.action+' 运行中';
    document.getElementById('act').className='badge'+(s.action==='idle'?'':' on');
    const [i,e]=s.volts;
    const io=document.getElementById('ivout'),eo=document.getElementById('evout');
    io.textContent=fmtV(i[1]);eo.textContent=fmtV(e[1]);
    io.className='vnum '+(i[1]===0?'':i[1]>=4500?'good':i[1]<3300?'sag':'');
    eo.className='vnum '+(e[1]===0?'':e[1]>=4500?'good':e[1]<3300?'sag':'');
    document.getElementById('iinfo').textContent=`输入 ${fmtV(i[0])} V · ${s.intake}`;
    document.getElementById('einfo').textContent=`输入 ${fmtV(e[0])} V · ${s.exhaust}`;
    document.getElementById('log').innerHTML=s.log.map(x=>
      `<div>${x.t} <b>${x.action}</b> ${x.detail} · 528:${fmtV(x.vout)}V 370:${fmtV(x.evout)}V</div>`).join('');
    drawChart(s.volt);
    if(!window._confInit){window._confInit=true;
      document.getElementById('inflate_s').value=s.conf.inflate_s;
      document.getElementById('deflate_s').value=s.conf.deflate_s;
      for(const [id,cur] of [['selIntake',s.conf.intake_uid],['selExhaust',s.conf.exhaust_uid]]){
        const sel=document.getElementById(id);
        sel.innerHTML='<option value="">（未绑定）</option>'+s.devices.map(d=>
          `<option value="${d.uid}" ${d.uid===cur?'selected':''}>${d.uid.slice(-8)} · ${d.port}</option>`).join('');
      }
    }
  }catch(e){}
}
refresh();setInterval(refresh,1000);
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
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == '/api/status':
            self._json({
                'ok': True, **_state, 'conf': _conf,
                'devices': [{'uid': d.get('uid'), 'port': d.get('port'),
                             'vin': d.get('status', {}).get('vin_mv'),
                             'vout': d.get('status', {}).get('vout_mv')}
                            for d in _cache['devices']],
                'volts': volts(), 'log': list(_log)[:15],
                'volt': [[round(t - _volt[0][0], 1) + _volt[0][0], ivin, ivout, evin, evout]
                         for (t, ivin, ivout, evin, evout) in _volt] if _volt else [],
            })
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)

    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n) or b'{}')
        except Exception:
            return self._json({'ok': False, 'error': 'bad json'}, 400)
        if self.path == '/api/macro':
            results = macro(body.get('action'))
            self._json({'ok': True, 'results': results})
        elif self.path == '/api/config':
            for k in ('intake_uid', 'exhaust_uid'):
                if k in body:
                    _conf[k] = str(body[k])
            for k in ('inflate_s', 'deflate_s'):
                if isinstance(body.get(k), (int, float)):
                    _conf[k] = max(0.5, min(12.0, float(body[k])))
            save_conf()
            log('config', f"intake=…{_conf['intake_uid'][-8:]} exhaust=…{_conf['exhaust_uid'][-8:]}")
            self._json({'ok': True})
        else:
            self._json({'ok': False, 'error': 'not found'}, 404)


def main():
    load_conf()
    threading.Thread(target=poller, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', 8084), Handler)
    print('dual-pump bench on 0.0.0.0:8084', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
