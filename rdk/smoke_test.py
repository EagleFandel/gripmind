#!/usr/bin/env python3
"""On-board smoke tests for the grasp stack. Run on the RDK: python3 smoke_test.py"""
import json
import time
import urllib.request


def call(port, path, body=None, timeout=3, method=None):
    url = f'http://127.0.0.1:{port}{path}'
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers={'Content-Type': 'application/json'},
        method=method)
    t0 = time.time()
    r = urllib.request.urlopen(req, timeout=timeout)
    dt = time.time() - t0
    raw = r.read()
    return r.status, dict(r.headers), (json.loads(raw) if raw else {}), dt


ok = fail = 0


def check(name, cond, detail=''):
    global ok, fail
    tag = 'PASS' if cond else 'FAIL'
    if cond:
        ok += 1
    else:
        fail += 1
    print(f'[{tag}] {name} {detail}', flush=True)


# T2: CORS preflight on the intent endpoint
st, hdr, _, _ = call(8082, '/api/intent', method='OPTIONS')
check('T2 OPTIONS preflight', st == 204 and
      hdr.get('Access-Control-Allow-Origin') == '*', f'status={st}')

# T3: pneumatic macros while the bridge probes USB ports every 3s
for a in ('grip', 'hold', 'release', 'estop'):
    try:
        st, _, r, dt = call(8080, '/api/macro', {'action': a})
        check(f'T3 pneumatic {a}', r.get('ok') is True, f'{dt:.2f}s')
    except Exception as e:
        check(f'T3 pneumatic {a}', False, repr(e))
    time.sleep(1)

# T4: intent spam x10 -> no wedge, bridge stays responsive
t0 = time.time()
results = []
for i in range(10):
    try:
        _, _, r, _ = call(8082, '/api/intent', {'cmd': 'grip' if i % 2 == 0 else 'release'})
        results.append(r.get('ok'))
    except Exception as e:
        results.append(repr(e))
spam_dt = time.time() - t0
check('T4 intent spam x10', all(r is True for r in results),
      f'{spam_dt:.1f}s total')
_, _, r, _ = call(8082, '/api/status', timeout=3)
check('T4 bridge responsive after spam', r.get('ok') is True,
      f"fps={r.get('fps')} lost={r.get('lost')} bad={r.get('bad')}")

# T6: servo offline -> fast clean error, no wedging
try:
    st, _, r, dt = call(8081, '/api/macro', {'action': 'grip'})
    check('T6 servo error path', dt < 3, f'{dt:.2f}s result={r}')
except Exception as e:
    check('T6 servo error path', False, repr(e))

# T7: panel aggregation
_, _, r, _ = call(8083, '/api/status')
check('T7 panel aggregates 3 services',
      all(r.get(k) is not None for k in ('fmg', 'servo', 'pneu')))

# T8: link quality snapshot
_, _, r, _ = call(8082, '/api/status')
check('T8 FMG link up', r.get('source') in ('usb', 'ble'),
      f"source={r.get('source')} fps={r.get('fps')} lost={r.get('lost')} bad={r.get('bad')}")


def get_raw(port, path, timeout=3):
    url = f'http://127.0.0.1:{port}{path}'
    return urllib.request.urlopen(url, timeout=timeout)


# T9: detector page + recording API (the /live closed loop)
try:
    html = get_raw(8082, '/live').read().decode('utf-8')
    hook = "post('/api/intent',{cmd:e})" in html
    check('T9 /live serves detector page',
          'FMG live' in html and hook,
          f'{len(html)} bytes, hook={hook}')
except Exception as e:
    check('T9 /live serves detector page', False, repr(e))

try:
    html = get_raw(8082, '/wiring').read().decode('utf-8')
    check('T9 /wiring serves wiring guide', len(html) > 1000, f'{len(html)} bytes')
except Exception as e:
    check('T9 /wiring serves wiring guide', False, repr(e))

try:
    st, _, r, _ = call(8082, '/api/label', {'label': 'grip'})
    check('T9 /api/label', r.get('ok') is True)
    _, _, r, _ = call(8082, '/api/record', {'action': 'start', 'note': 'smoke test'})
    rec_name = r.get('name')
    time.sleep(1.5)
    _, _, r, _ = call(8082, '/api/record', {'action': 'stop'})
    call(8082, '/api/label', {'label': 'rest'})
    ok_rec = bool(rec_name) and r.get('name') == rec_name
    check('T9 record start/stop', ok_rec, f'name={rec_name}')
    csv = get_raw(8082, f'/recordings/{rec_name}').read().decode('utf-8')
    rows = [l for l in csv.splitlines() if l and l[0] not in '#t']
    check('T9 recording has labelled rows',
          len(rows) > 100 and ',grip,' in csv and '# note: smoke test' in csv,
          f'{len(rows)} rows')
    _, _, r, _ = call(8082, '/api/recordings')
    check('T9 /api/recordings lists it',
          any(x.get('name') == rec_name for x in r),
          f'{len(r)} file(s)')
except Exception as e:
    check('T9 recording API', False, repr(e))

try:
    resp = get_raw(8082, '/stream', timeout=5)
    t0 = time.time()
    raw = b''
    while time.time() - t0 < 2 and len(raw) < 65536:
        raw += resp.read1(4096) if hasattr(resp, 'read1') else resp.read(4096)
    resp.close()
    msgs = [json.loads(l[5:]) for l in raw.decode('utf-8', 'ignore').splitlines()
            if l.startswith('data:')]
    check('T9 /stream SSE frames',
          len(msgs) >= 10 and any(m['s'] for m in msgs),
          f'{len(msgs)} msgs in 2s')
    st = msgs[-1]['st'] if msgs else {}
    need = ('connected', 'port', 'error', 'frames', 'crc_err', 'dropped',
            'rate', 'stats', 'label', 'rec', 'pins')
    check('T9 /stream status shape',
          all(k in st for k in need),
          f"connected={st.get('connected')} rate={st.get('rate')} port={st.get('port')}")
except Exception as e:
    check('T9 /stream SSE', False, repr(e))

print(f'\n{ok} passed, {fail} failed', flush=True)
