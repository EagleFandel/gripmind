#!/usr/bin/env python3
"""Final unified panel: engineering console + user experience.

Engineering: /console (full control: servo limits, pneumatic, FMG debug)
Experience: /experience (simulated control, no calibration required)
Showcase: / (landing page)

Proxies to :8080 (pneu), :8081 (servo), :8082 (fmg).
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


# Engineering console - full control
CONSOLE_PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GripMind 工程控制台</title>
<style>
/* warm look, the same as the FMG pages: paper, ink, clay = grip / close, sage = open */
:root{--bg:#F5EFE6;--card:#FFFCF7;--line:#E7DCCC;--ink:#2E2621;--mute:#7C6E63;--clay:#C2593F;--sage:#4E7D66;--honey:#D9A441;
  --ok:#4E7D66;--warn:#B57A1E;--bad:#9E2B22;--serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,"Source Han Serif SC","Songti SC",serif}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:system-ui,-apple-system,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:900px;margin:0 auto;padding:24px 16px 60px}
h1{font-family:var(--serif);font-size:28px;font-weight:600;margin:8px 0 4px}
.sub{color:var(--mute);font-size:13px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:16px;box-shadow:0 1px 2px rgba(80,50,20,.05)}
.card h2{margin:0 0 12px;font-family:var(--serif);font-size:20px;font-weight:600}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0}
button{font-family:inherit;cursor:pointer;border:none;border-radius:10px;transition:filter .15s}
button:hover{filter:brightness(1.08)}
.big{flex:1;min-width:100px;padding:16px 6px;font-size:17px;font-weight:600;color:#fff}
.grip{background:var(--clay)}.open{background:var(--sage)}.estop{background:var(--bad)}
.hold{background:#8A7457}.torque{background:#A89C8C}
.small{padding:8px 14px;font-size:14px;background:var(--card);color:var(--ink);border:1px solid var(--line)}
.small:hover{border-color:var(--mute);filter:none}
.badge{display:inline-block;padding:3px 11px;border-radius:999px;font-size:13px;font-family:system-ui,sans-serif;font-weight:400;background:#F1EADF}
.badge.on{background:var(--sage);color:#fff}.badge.error{background:var(--warn);color:#fff}
.kv{font-family:ui-monospace,monospace;font-size:12px;color:var(--mute)}
.hint{font-size:12px;color:var(--mute);margin-top:6px}
label{font-size:13px;color:var(--mute);display:block;margin-bottom:2px}
select,input{font-family:inherit;font-size:14px;padding:7px 10px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--ink)}
.chbar{display:flex;align-items:center;gap:8px;margin:3px 0;font-family:ui-monospace,monospace;font-size:11px}
.chbar .n{width:28px;color:var(--mute)}
.chbar .track{flex:1;height:10px;background:#F1EADF;border-radius:5px;overflow:hidden}
.chbar .fill{height:100%;background:#C98A4B;transition:width .15s linear}
.chbar .v{width:60px;text-align:right;color:var(--mute)}
.posbig{font-size:48px;font-family:var(--serif);font-weight:600;font-variant-numeric:tabular-nums;line-height:1.1}
.bar{height:12px;background:#F1EADF;border-radius:6px;position:relative;margin-top:8px;cursor:pointer;touch-action:none}
.bar .zone{position:absolute;top:0;height:100%;background:#D6E4DA;border-radius:6px}
.bar .tgt{position:absolute;top:-4px;width:3px;height:20px;background:var(--honey);display:none}
.bar .dot{position:absolute;top:-3px;width:7px;height:18px;border-radius:4px;background:var(--ink);transition:left .15s linear}
#identifyPanel{border:1px solid var(--honey);background:#FFF6E6;border-radius:10px;padding:10px;margin-top:10px}
.log{font-family:ui-monospace,monospace;font-size:12px;max-height:110px;overflow-y:auto;margin-top:6px}
.log div{padding:1px 0;border-bottom:1px dashed var(--line)}
#trip{display:none;background:#F8E3DE;border:1px solid var(--bad);color:var(--bad);border-radius:10px;padding:8px 12px;margin-bottom:10px;font-size:13px}
#toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);background:var(--ink);color:#FFF8EE;padding:8px 16px;border-radius:10px;font-size:14px;opacity:0;transition:opacity .3s;pointer-events:none;max-width:90vw}
.links{text-align:center;margin-top:10px;font-size:13px}
.links a{color:var(--ink);margin:0 8px}
.devwrap{max-width:1440px;margin:0 auto 40px;padding:0 16px}
.devwrap h2{font-family:var(--serif);font-weight:600;font-size:22px;margin:10px 0 4px}
.devwrap iframe{display:block;width:100%;height:1600px;border:1px solid var(--line);border-radius:14px;background:var(--bg)}
</style>
</head>
<body>
<main>
<h1>GripMind 工程控制台</h1>
<div class="sub">
<span class="badge" id="b-fmg">FMG …</span>
<span class="badge" id="b-servo">舵机 …</span>
<span class="badge" id="b-pneu">气动 …</span>
· <span id="clock"></span>
</div>

<div class="card">
<h2>FMG 臂环 → 意图 <span class="badge" id="intentState">等待 /live 识别</span></h2>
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
<button class="small" onclick="window.open('http://'+location.hostname+':8082/live')">检测/校准页 ↗</button>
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
<div class="bar" id="servoBar"><div class="zone" id="servoZone"></div><div class="tgt" id="servoTarget"></div><div class="dot" id="dot"></div></div>
<div class="hint">按住进度条拖动可直接控制舵机，范围受软限位保护。</div>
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
<div class="row" style="margin-top:12px">
<div><label>张开位置</label><input id="openPos" type="number" style="width:80px" value="4074"></div>
<div><label>握紧位置</label><input id="gripPos" type="number" style="width:80px" value="502"></div>
<div><label>速度</label><input id="speed" type="number" style="width:80px" value="1000"></div>
<div style="align-self:flex-end"><button class="small" onclick="saveServoConf()">保存舵机配置</button></div>
</div>
</div>

<div class="card">
<h2>气动软体手套（单泵+电磁阀）</h2>
<div class="kv" id="pneukv">—</div>
<div class="row" style="margin-top:12px">
<button class="big grip" onclick="pneu('grip')">充气</button>
<button class="big hold" onclick="pneu('hold')">保持</button>
<button class="big open" onclick="pneu('release')">放气</button>
<button class="big estop" onclick="pneu('estop')">急停</button>
</div>
<div class="row" style="margin-top:12px">
<b>气泵</b><span class="kv" id="pumpBinding">未绑定</span>
<button class="small" onclick="pneuChannel('pump',true)">开</button>
<button class="small" onclick="pneuChannel('pump',false)">关</button>
</div>
<div class="row">
<b>电磁阀</b><span class="kv" id="valveBinding">未绑定</span>
<button class="small" onclick="pneuChannel('valve',true)">开</button>
<button class="small" onclick="pneuChannel('valve',false)">关</button>
</div>
<div class="row">
<button class="small" id="identifyBtn" onclick="startIdentify()">短脉冲识别气泵/电磁阀</button>
<span class="hint">每个设备只通电 0.6 秒，结束后自动关闭；请按实际动作确认。</span>
</div>
<div id="identifyPanel" style="display:none">
<div class="kv" id="identifyText">准备识别</div>
<div class="row" id="identifyAnswers" style="display:none">
<button class="small" onclick="identifyAnswer('pump')">刚才动的是气泵</button>
<button class="small" onclick="identifyAnswer('valve')">刚才动的是电磁阀</button>
<button class="small" onclick="identifyAnswer('none')">没反应/跳过</button>
<button class="small" onclick="finishIdentify()">取消</button>
</div>
</div>
<div class="row" style="margin-top:12px">
<div><label>充气秒数</label><input id="inflateS" type="number" step="0.5" style="width:80px" value="4"></div>
<div><label>放气秒数</label><input id="deflateS" type="number" step="0.5" style="width:80px" value="4"></div>
<div style="align-self:flex-end"><button class="small" onclick="savePneuConf()">保存气动配置</button></div>
</div>
</div>

<div class="links">
<a href="/">← 返回演示页</a> · <a href="/experience">用户体验页</a> · 独立页面：<a id="l0" target="_blank">气动 :8080</a><a id="l1" target="_blank">舵机 :8081</a><a id="l2" target="_blank">FMG :8082</a>
</div>
</main>
<section class="devwrap">
<h2>FMG 检测开发</h2>
<div class="hint" style="margin:0 0 8px">全部测试、实时波形、带标签录制、训练、调试开关（来自 FMG 桥接 :8082/dev，与用户页 :8082/live 共用同一个检测器）。</div>
<iframe id="fmgdev" title="FMG dev"></iframe>
</section>
<div id="toast"></div>
<script>
let S = null, P_CONF = null, SV_CONF = null;
let identifyQueue = [], identifyCurrent = null, identified = {};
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
async function saveServoConf() {
  const r = await proxy(8081, '/api/config', {
    open_pos: +document.getElementById('openPos').value,
    grip_pos: +document.getElementById('gripPos').value,
    speed: +document.getElementById('speed').value
  });
  toast(r.ok ? '舵机配置已保存' : ('失败: ' + r.error), !r.ok);
}
async function pneu(a) {
  const r = await proxy(8080, '/api/macro', {action: a});
  toast(r.ok ? '已执行' : ('失败: ' + r.error), !r.ok);
}
async function savePneuConf() {
  const values = {
    inflate_s: +document.getElementById('inflateS').value,
    deflate_s: +document.getElementById('deflateS').value
  };
  const r = await proxy(8080, '/api/config', values);
  if (r.ok && P_CONF) Object.assign(P_CONF, values);
  toast(r.ok ? '气动配置已保存' : ('失败: ' + r.error), !r.ok);
}
async function pneuChannel(ch, on) {
  const r = await proxy(8080, '/api/cmd', {ch, on});
  toast(r.ok ? `${ch === 'pump' ? '气泵' : '电磁阀'}已${on ? '开' : '关'}` : ('失败: ' + r.error), !r.ok);
  refresh();
}
function updatePneuBindings() {
  if (!P_CONF || !P_CONF.channels) return;
  for (const ch of ['pump', 'valve']) {
    const uid = P_CONF.channels[ch].uid;
    const dev = S && S.pneu && (S.pneu.devices || []).find(d => d.uid === uid);
    document.getElementById(ch + 'Binding').textContent = uid ?
      `${uid.slice(0, 11)}… · ${dev ? (dev.online ? '在线' : '离线') : '未发现'} · ${uid.slice(-4)}` : '未绑定';
  }
}
async function startIdentify() {
  await proxy(8082, '/api/config', {backend: 'off'});
  const p = await proxy(8080, '/api/status');
  P_CONF = await proxy(8080, '/api/config');
  identifyQueue = (p.devices || []).filter(d => d.online);
  identified = {};
  if (!identifyQueue.length) return toast('没有在线直流开关', true);
  document.getElementById('identifyPanel').style.display = 'block';
  document.getElementById('identifyBtn').disabled = true;
  nextIdentify();
}
async function nextIdentify() {
  if ((identified.pump && identified.valve) || !identifyQueue.length) return finishIdentify();
  identifyCurrent = identifyQueue.shift();
  document.getElementById('identifyAnswers').style.display = 'none';
  document.getElementById('identifyText').textContent = `正在测试 ${identifyCurrent.uid}：通电 0.6 秒…`;
  const r = await proxy(8080, '/api/identify', {uid: identifyCurrent.uid});
  document.getElementById('identifyText').textContent = r.ok ?
    `刚才 ${identifyCurrent.uid} 对应的哪个部件动作了？` : `脉冲失败：${r.error}。可以跳过。`;
  document.getElementById('identifyAnswers').style.display = 'flex';
}
async function identifyAnswer(role) {
  if (role === 'none') return nextIdentify();
  const other = role === 'pump' ? 'valve' : 'pump';
  P_CONF.channels[role].uid = identifyCurrent.uid;
  if (P_CONF.channels[other].uid === identifyCurrent.uid) P_CONF.channels[other].uid = '';
  const r = await proxy(8080, '/api/config', {channels: P_CONF.channels});
  if (!r.ok) return toast('绑定保存失败: ' + r.error, true);
  identified[role] = identifyCurrent.uid;
  updatePneuBindings();
  nextIdentify();
}
function finishIdentify() {
  document.getElementById('identifyPanel').style.display = 'none';
  document.getElementById('identifyBtn').disabled = false;
  identifyQueue = [];
  refresh();
}
const servoBar = document.getElementById('servoBar');
let servoDragging = false, lastServoDrag = 0;
function updateServoZone() {
  if (!SV_CONF) return;
  const lo = Math.min(SV_CONF.min_limit, SV_CONF.max_limit);
  const hi = Math.max(SV_CONF.min_limit, SV_CONF.max_limit);
  const zone = document.getElementById('servoZone');
  zone.style.left = (lo / 4095 * 100) + '%';
  zone.style.width = ((hi - lo) / 4095 * 100) + '%';
}
function servoBarPos(e) {
  const r = servoBar.getBoundingClientRect();
  const x = Math.max(0, Math.min(r.width, e.clientX - r.left));
  const lo = SV_CONF ? Math.min(SV_CONF.min_limit, SV_CONF.max_limit) : 0;
  const hi = SV_CONF ? Math.max(SV_CONF.min_limit, SV_CONF.max_limit) : 4095;
  return Math.round(lo + x / r.width * (hi - lo));
}
async function dragServo(e, final) {
  const now = Date.now();
  if (!final && now - lastServoDrag < 120) return;
  lastServoDrag = now;
  const pos = servoBarPos(e);
  const target = document.getElementById('servoTarget');
  target.style.display = 'block';
  target.style.left = (pos / 4095 * 100) + '%';
  const r = await proxy(8081, '/api/move', {pos});
  if (!r.ok) toast('失败: ' + r.error, true);
}
servoBar.addEventListener('pointerdown', e => {
  e.preventDefault();
  servoDragging = true;
  servoBar.setPointerCapture(e.pointerId);
  dragServo(e, true);
});
servoBar.addEventListener('pointermove', e => { if (servoDragging) dragServo(e, false); });
servoBar.addEventListener('pointerup', e => {
  servoDragging = false;
  dragServo(e, true);
  setTimeout(() => document.getElementById('servoTarget').style.display = 'none', 800);
});
servoBar.addEventListener('pointercancel', () => { servoDragging = false; });
const FMG_AVG = 10;
let fmgHistory = Array.from({length: 8}, () => []), fmgLiveMv = null, lastFmgPaint = 0;
function renderFmgChannels(mv) {
  if (!mv || mv.length !== 8) return;
  const top = Math.max(100, ...mv) * 1.1;
  document.getElementById('channels').innerHTML = mv.map((v, i) =>
    `<div class="chbar"><span class="n">ch${i+1}</span><div class="track"><div class="fill" style="width:${Math.min(100, v/top*100)}%"></div></div><span class="v">${Math.round(v)} mV</span></div>`).join('');
}
// the bridge's stream (this server has none). A drop without an error (the laptop's address changed) leaves it quiet:
// reopen after 3 s without a message, the bridge sends every 50 ms.
let fmgEvents = null, fmgLast = 0;
function fmgOpen() {
  if (fmgEvents) fmgEvents.close();
  fmgLast = performance.now();
  fmgEvents = new EventSource(location.protocol + '//' + location.hostname + ':8082/stream');
  fmgEvents.onmessage = fmgMessage;
  fmgEvents.onerror = () => { fmgLiveMv = null; };
}
setInterval(() => { if (performance.now() - fmgLast > 3000) { fmgLiveMv = null; fmgOpen(); } }, 1000);
function fmgMessage(e) {
  fmgLast = performance.now();
  const m = JSON.parse(e.data);
  for (const row of m.s) {
    for (let c = 0; c < 8; c++) {
      fmgHistory[c].push(row[c+1]);
      if (fmgHistory[c].length > FMG_AVG) fmgHistory[c].shift();
    }
  }
  if (!m.s.length) return;
  fmgLiveMv = fmgHistory.map(values => values.reduce((a, b) => a + b, 0) / values.length);
  const now = performance.now();
  if (now - lastFmgPaint >= 100) {
    lastFmgPaint = now;
    renderFmgChannels(fmgLiveMv);
  }
}
fmgOpen();
function badge(id, text, on) {
  const b = document.getElementById(id);
  b.textContent = text; b.className = 'badge ' + (on ? 'on' : 'error');
}
async function refresh() {
  try {
    S = await (await fetch('/api/status')).json();
    const f = S.fmg;
    if (f) {
      badge('b-fmg', f.source ? (f.source === 'usb' ? 'FMG USB' : 'FMG BLE') : 'FMG 未连', !!f.source);
      document.getElementById('linkinfo').textContent =
        `${f.fps} 帧/秒 · 丢帧 ${f.lost} · 坏帧 ${f.bad}` + (f.error ? ` · ${f.error}` : '');
      if (!fmgLiveMv) renderFmgChannels(f.mv || []);
      document.getElementById('backend').value = f.backend;
      const gesture = f.last_intent && f.last_intent.cmd;
      const intentEl = document.getElementById('intentState');
      intentEl.textContent = gesture === 'grip' ? `Close · 屈 · ${f.last_intent.t}` :
        gesture === 'release' ? `Open · 伸 · ${f.last_intent.t}` : '等待 /live 识别';
      intentEl.className = 'badge ' + (gesture ? 'on' : '');
      document.getElementById('log').innerHTML = (f.log || []).slice(0, 6).map(e =>
        `<div>${e.t} <b>${e.cmd}</b> → ${e.results.join('；')}</div>`).join('');
    } else badge('b-fmg', 'FMG 服务离线', false);
    const sv = S.servo;
    if (sv) {
      const online = sv.pos != null && !sv.error;
      badge('b-servo', online ? `舵机 ${sv.volt?.toFixed(1)}V` : '舵机未连', online);
      document.getElementById('pos').textContent = sv.pos == null ? '—' : sv.pos;
      document.getElementById('dot').style.left = sv.pos == null ? '0%' : (sv.pos / 4095 * 100) + '%';
      const ld = sv.load == null ? '—' : ((sv.load_dir < 0 ? '−' : '') + sv.load);
      document.getElementById('servokv').textContent =
        `负载 ${ld} · 温度 ${sv.temp ?? '—'}°C · ${sv.moving ? '运动中' : '静止'}` + (sv.error ? ` · ${sv.error}` : '');
      document.getElementById('trip').style.display = sv.tripped ? 'block' : 'none';
    } else badge('b-servo', '舵机服务离线', false);
    const p = S.pneu;
    if (p) {
      const n = (p.devices || []).filter(d => d.online).length;
      badge('b-pneu', n >= 1 ? `气动 ${n} 路在线` : '气动设备缺', n >= 1);
      document.getElementById('pneukv').textContent =
        `气泵 ${p.state?.pump ?? '—'} · 电磁阀 ${p.state?.valve ?? '—'}` + (p.in_remaining > 0 ? ` · 充气剩 ${p.in_remaining}s` : '');
      updatePneuBindings();
    } else badge('b-pneu', '气动服务离线', false);
  } catch (e) {}
}
for (const [id, port] of [['l0', 8080], ['l1', 8081], ['l2', 8082]])
  document.getElementById(id).href = location.protocol + '//' + location.hostname + ':' + port;
Promise.all([proxy(8080, '/api/config'), proxy(8081, '/api/config')]).then(([p, sv]) => {
  P_CONF = p;
  SV_CONF = sv;
  if (p.channels) {
    document.getElementById('inflateS').value = p.inflate_s;
    document.getElementById('deflateS').value = p.deflate_s;
  }
  updateServoZone();
  updatePneuBindings();
});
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

# User experience - simulated control
EXPERIENCE_PAGE = r"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>想动，就能动</title>
<style>
:root{--bg:#FAF7F2;--card:#FFF;--line:#E8E2D8;--ink:#23324A;--mute:#8A93A3;--soft:#5B6B82;--teal:#2AA9A0;--teal-soft:#E4F3F1;--teal-deep:#178076;--amber:#E8A23D;--amber-soft:#FCF1DF;--bad:#D2605A}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.75 system-ui,sans-serif;min-height:100vh;display:flex;flex-direction:column}
.wrap{flex:1;width:100%;max-width:920px;margin:0 auto;padding:0 24px 40px}
.top{display:flex;justify-content:space-between;align-items:center;padding:22px 0 8px}
.brand{font-weight:600;font-size:17px}
.brand em{font-style:normal;color:var(--teal-deep)}
.conn{display:flex;align-items:center;gap:7px;font-size:13px;color:var(--mute)}
.conn i{width:8px;height:8px;border-radius:50%;background:var(--mute)}
.conn.on i{background:var(--teal);box-shadow:0 0 0 3px var(--teal-soft)}
.conn.off i{background:var(--bad)}
.conn.wait i{background:var(--amber)}
.screen{display:none;animation:rise .55s ease}
.screen.active{display:block}
@keyframes rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
h1{font-size:clamp(34px,5vw,52px);font-weight:300;line-height:1.25;margin:14px 0 16px;letter-spacing:.01em}
h1 b{font-weight:600;color:var(--teal-deep)}
.lead{font-size:18px;color:var(--soft);max-width:30em;margin:0 0 28px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:26px 28px;box-shadow:0 2px 12px rgba(35,50,74,.05);margin-bottom:20px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;font:inherit;font-size:18px;font-weight:500;cursor:pointer;border:none;border-radius:14px;padding:16px 34px;background:var(--teal);color:#fff;transition:background .2s,transform .1s;min-height:56px}
.btn:hover{background:var(--teal-deep)}
.btn:active{transform:scale(.98)}
.btn:disabled{background:var(--line);color:var(--mute);cursor:not-allowed}
.btnrow{display:flex;gap:14px;flex-wrap:wrap;align-items:center;margin-top:8px}
.hero{display:grid;grid-template-columns:1.1fr .9fr;gap:24px;align-items:center}
@media(max-width:760px){.hero{grid-template-columns:1fr}}
.herofig{background:var(--teal-soft);border-radius:18px;aspect-ratio:1;display:flex;align-items:center;justify-content:center}
.herofig canvas{width:100%;height:100%}
.cmdstate{text-align:center}
.cmdbig{font-size:clamp(48px,8vw,84px);font-weight:600;line-height:1.1;transition:color .4s;min-height:1.2em}
.cmdbig.grip{color:var(--teal-deep)}.cmdbig.open{color:var(--amber)}
.cmdsub{color:var(--mute);font-size:16px;margin-top:6px}
.pulse{animation:pulse .5s ease}
@keyframes pulse{0%{transform:scale(1)}30%{transform:scale(1.04)}100%{transform:scale(1)}}
.actchips{display:flex;gap:10px;justify-content:center;margin-top:16px;flex-wrap:wrap}
.actchip{font-size:13px;padding:6px 16px;border-radius:999px;border:1px solid var(--line);color:var(--mute);background:#fff}
.actchip.on{background:var(--teal);border-color:var(--teal);color:#fff}
footer{padding:18px 0;text-align:center;font-size:13px;color:var(--mute);border-top:1px solid var(--line)}
footer a{color:var(--soft)}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<div class="wrap">
<div class="top">
<div class="brand">地瓜不坏 · <em>想动，就能动</em></div>
<div class="conn wait" id="conn"><i></i><span id="connText">连接中…</span></div>
</div>

<section class="screen active" id="scr0">
<div class="hero">
<div>
<h1>念头还在，<br>就让它<b>动起来</b>。</h1>
<p class="lead">卒中之后，「想握拳」的念头还在，手却不听使唤。前臂上的这条臂环能听见这个念头，机械手替它完成。接下来一分钟，你亲自试试。</p>
<div class="btnrow">
<button class="btn" onclick="go(1)">开始体验 →</button>
</div>
</div>
<div class="herofig"><canvas id="heroHand"></canvas></div>
</div>
</section>

<section class="screen" id="scr1">
<h2>现在，试着握紧</h2>
<p class="desc">想一个「握拳」的念头，真的握紧你的拳头——机械手会跟着你。</p>
<div class="card">
<div style="display:grid;grid-template-columns:1fr 1fr;gap:20px;align-items:center">
<div class="herofig" id="handFig"><canvas id="expHand"></canvas></div>
<div class="cmdstate">
<div class="cmdbig" id="cmdBig">放松</div>
<div class="cmdsub" id="cmdSub">等待你的动作…</div>
<div class="actchips">
<span class="actchip" id="chipServo">舵机外骨骼</span>
<span class="actchip" id="chipPneu">气动软体手套</span>
</div>
</div>
</div>
<div style="margin-top:18px;text-align:center">
<button class="btn" onclick="simGrip()">模拟握紧</button>
<button class="btn" onclick="simOpen()" style="background:var(--amber);margin-left:10px">模拟张开</button>
</div>
</div>
<div class="btnrow">
<button class="btn" onclick="go(0)" style="background:var(--mute)">回到开始</button>
</div>
</section>
</div>

<footer>
DDC 2026 地瓜机器人黑客松 · 地瓜不坏 · <a href="/console">工程后台</a>
</footer>

<script>
{
const $ = s => document.querySelector(s);
const host = location.hostname;
let st = null, connected = false;

function setConn(state, text) {
  const c = $('#conn');
  c.className = 'conn ' + state;
  $('#connText').textContent = text;
  connected = state === 'on';
}

function connect() {
  setConn('wait', '连接中…');
  const es = new EventSource(`http://${host}:8082/stream`);
  let last = performance.now();   // quiet for 3 s: the link dropped without an error, reopen
  const watch = setInterval(() => { if (performance.now() - last > 3000) { clearInterval(watch); es.close(); connect(); } }, 1000);
  es.onmessage = e => {
    last = performance.now();
    const m = JSON.parse(e.data);
    st = m.st;
    if (st && st.connected) {
      setConn('on', `臂环在线 · ${(st.rate || 0).toFixed(0)} Hz`);
    } else {
      setConn('off', (st && st.error) || '等待臂环');
    }
  };
  es.onerror = () => {
    setConn('wait', '连接中断，重连中…');
    if (es.readyState === EventSource.CLOSED) { clearInterval(watch); setTimeout(connect, 3000); }
  };
}
connect();

let step = 0;
function go(n) {
  step = n;
  for (let i = 0; i < 2; i++) {
    $('#scr' + i).classList.toggle('active', i === n);
  }
  window.scrollTo({top: 0, behavior: 'smooth'});
}

async function post(path, body) {
  try {
    return await (await fetch(`http://${host}:8082${path}`, {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})).json();
  } catch (e) { return {}; }
}

let handAnim = 'rest', handTarget = 'rest';
async function simGrip() {
  await post('/api/intent', {cmd: 'grip'});
  $('#cmdBig').textContent = '握紧';
  $('#cmdBig').className = 'cmdbig grip';
  handTarget = 'fist';
  $('#handFig').classList.remove('pulse'); void $('#handFig').offsetWidth;
  $('#handFig').classList.add('pulse');
  $('#cmdSub').textContent = '机械手已握紧';
}
async function simOpen() {
  await post('/api/intent', {cmd: 'release'});
  $('#cmdBig').textContent = '张开';
  $('#cmdBig').className = 'cmdbig open';
  handTarget = 'open';
  $('#handFig').classList.remove('pulse'); void $('#handFig').offsetWidth;
  $('#handFig').classList.add('pulse');
  $('#cmdSub').textContent = '机械手已张开';
}

async function pollIntent() {
  try {
    const r = await (await fetch(`http://${host}:8082/api/status`)).json();
    $('#chipServo').classList.toggle('on', !!(r.actuators && r.actuators.servo));
    $('#chipPneu').classList.toggle('on', !!(r.actuators && r.actuators.pneumatic));
  } catch (e) {}
}
setInterval(pollIntent, 700);

const HAND = (() => {
  let curl = 0.15;
  function draw(cv, target) {
    const goal = target === 'fist' ? 1 : target === 'open' ? 0 : 0.15;
    curl += (goal - curl) * 0.12;
    const g = cv.getContext('2d');
    const W = cv.width = cv.clientWidth * (window.devicePixelRatio || 1);
    const H = cv.height = cv.clientHeight * (window.devicePixelRatio || 1);
    g.clearRect(0, 0, W, H);
    g.save();
    g.translate(W / 2, H * 0.62);
    const s = Math.min(W, H) / 260;
    g.scale(s, s);
    g.fillStyle = '#F0D9C4';
    g.strokeStyle = '#C9A583'; g.lineWidth = 2.5;
    g.beginPath();
    g.roundRect(-46, -30, 92, 96, 26);
    g.fill(); g.stroke();
    const fingers = [{x: -33, len: 62, w: 15}, {x: -11, len: 74, w: 16},
                     {x: 11, len: 70, w: 16}, {x: 33, len: 56, w: 14}];
    for (const f of fingers) {
      const bend = curl * 1.5;
      g.save();
      g.translate(f.x, -28);
      g.rotate(-bend * 0.9);
      g.fillStyle = '#F0D9C4';
      g.beginPath(); g.roundRect(-f.w / 2, -f.len, f.w, f.len + 6, f.w / 2);
      g.fill(); g.stroke();
      g.translate(0, -f.len + 4);
      g.rotate(-bend * 0.8);
      g.beginPath(); g.roundRect(-f.w / 2 + 1, -f.len * 0.5, f.w - 2, f.len * 0.55, f.w / 2);
      g.fill(); g.stroke();
      g.restore();
    }
    g.save();
    g.translate(-44, 6); g.rotate(0.5 + curl * 0.7);
    g.beginPath(); g.roundRect(-9, -46, 18, 52, 9); g.fill(); g.stroke();
    g.restore();
    g.restore();
  }
  return {draw};
})();

function handLoop() {
  const target = step === 1 ? handTarget : handAnim;
  for (const id of ['heroHand', 'expHand']) {
    const cv = document.getElementById(id);
    if (cv && cv.clientWidth > 0 && cv.offsetParent !== null) HAND.draw(cv, target);
  }
  requestAnimationFrame(handLoop);
}
requestAnimationFrame(handLoop);
}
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

    def _html(self, body):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
                body = CONSOLE_PAGE.encode('utf-8')
            self._html(body)
        elif path.rstrip('/') in ('/console', '/console.html'):
            self._html(CONSOLE_PAGE.encode('utf-8'))
        elif path == '/experience':
            self._html(EXPERIENCE_PAGE.encode('utf-8'))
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
