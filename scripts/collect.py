# -*- coding: utf-8 -*-
"""节点采集 + 验活 + 生成订阅。在 GitHub Actions 里运行，输出到 docs/。"""
import base64
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, 'docs')
CACHE = os.path.join(ROOT, '.cache')
XRAY = os.environ.get('XRAY_BIN', os.path.join(ROOT, 'xray', 'xray'))
TARGET = os.environ.get('TEST_TARGET', 'https://www.gstatic.com/generate_204')
MAX_TOTAL = int(os.environ.get('MAX_TOTAL', '9000'))
MAX_ALIVE = int(os.environ.get('MAX_ALIVE', '300'))
BATCH = int(os.environ.get('BATCH', '200'))
TIMEOUT = float(os.environ.get('TEST_TIMEOUT', '6'))
BASE_PORT = 9600
OK_CODES = {'200', '204', '301', '302', '403'}

METHODS = {
    'aes-256-gcm', 'aes-128-gcm', 'chacha20-ietf-poly1305', 'chacha20-poly1305', 'xchacha20-ietf-poly1305',
    'aes-128-ctr', 'aes-192-ctr', 'aes-256-ctr', 'aes-128-cfb', 'aes-256-cfb',
}
NETS = {'tcp', 'ws', 'grpc'}


def b64d(s):
    s = s.strip().replace('-', '+').replace('_', '/')
    s += '=' * (-len(s) % 4)
    try:
        return base64.b64decode(s).decode('utf-8', 'ignore')
    except Exception:
        return ''


def parse(uri):
    try:
        if uri.startswith('vmess://'):
            j = json.loads(b64d(uri[8:]))
            net = (j.get('net') or 'tcp').lower()
            security = 'tls' if str(j.get('tls')).lower() in ('tls', 'reality') else ''
            ob = {'protocol': 'vmess',
                  'settings': {'vnext': [{'address': j['add'], 'port': int(j['port']),
                                          'users': [{'id': j['id'], 'alterId': int(j.get('aid') or 0), 'security': 'auto'}]}]},
                  'streamSettings': {'network': net}}
            if net == 'ws':
                ob['streamSettings']['wsSettings'] = {'path': j.get('path') or '/',
                                                      'headers': {'Host': j.get('host') or j['add']}}
            if net == 'grpc':
                ob['streamSettings']['grpcSettings'] = {'serviceName': j.get('path') or ''}
            if security:
                ob['streamSettings']['security'] = 'tls'
                ob['streamSettings']['tlsSettings'] = {'serverName': j.get('sni') or j.get('host') or j['add']}
            return ob
        u = urllib.parse.urlparse(uri)
        q = urllib.parse.parse_qs(u.query)
        net = (q.get('type', ['tcp'])[0] or 'tcp').lower()
        sec = q.get('security', [''])[0].lower()
        sni = q.get('sni', [''])[0] or q.get('peer', [''])[0]
        ss = {'network': net}
        if net == 'ws':
            ss['wsSettings'] = {'path': q.get('path', ['/'])[0] or '/',
                                'headers': {'Host': q.get('host', [''])[0] or u.hostname}}
        elif net == 'grpc':
            ss['grpcSettings'] = {'serviceName': q.get('serviceName', [''])[0]}
        if sec == 'tls':
            ss['security'] = 'tls'
            ss['tlsSettings'] = {'serverName': sni or u.hostname}
        elif sec == 'reality':
            ss['security'] = 'reality'
            ss['realitySettings'] = {'serverName': sni or u.hostname,
                                     'fingerprint': q.get('fp', ['chrome'])[0],
                                     'publicKey': q.get('pbk', [''])[0],
                                     'shortId': q.get('sid', [''])[0],
                                     'spiderX': q.get('spx', ['/'])[0]}
        if u.scheme == 'vless':
            user = {'id': u.username, 'encryption': 'none'}
            if q.get('flow'):
                user['flow'] = q['flow'][0]
            return {'protocol': 'vless',
                    'settings': {'vnext': [{'address': u.hostname, 'port': u.port, 'users': [user]}]},
                    'streamSettings': ss}
        if u.scheme == 'trojan':
            return {'protocol': 'trojan',
                    'settings': {'servers': [{'address': u.hostname, 'port': u.port, 'password': u.username}]},
                    'streamSettings': ss}
        if u.scheme == 'ss':
            if '@' in u.netloc:
                user, host = u.netloc.split('@', 1)
                try:
                    m, pw = b64d(user).split(':', 1)
                except Exception:
                    return None
            else:
                dec = b64d(u.netloc)
                m, pw, host = re.match(r'(.+?):(.+?)@(.+)', dec).groups()
            h, p = host.rsplit(':', 1)
            return {'protocol': 'shadowsocks',
                    'settings': {'servers': [{'address': h, 'port': int(p), 'method': m, 'password': pw}]},
                    'streamSettings': {'network': 'tcp'}}
    except Exception:
        return None
    return None


def endpoint(ob):
    s = ob['settings']
    if 'vnext' in s:
        v = s['vnext'][0]
        return str(v['address']), int(v['port'])
    srv = s['servers'][0]
    return str(srv['address']), int(srv['port'])


def valid(ob):
    try:
        st = ob.get('streamSettings', {})
        if st.get('network') not in NETS:
            return False
        if st.get('security') == 'reality':
            return False
        if ob['protocol'] == 'shadowsocks':
            srv = ob['settings']['servers'][0]
            return srv['method'] in METHODS and bool(srv.get('password')) and 0 < int(srv['port']) < 65536
        if ob['protocol'] in ('vless', 'vmess'):
            v = ob['settings']['vnext'][0]
            uid = str(v['users'][0].get('id') or '').replace('-', '')
            return bool(v.get('address')) and 0 < int(v['port']) < 65536 and len(uid) >= 16
        srv = ob['settings']['servers'][0]
        return bool(srv.get('address')) and bool(srv.get('password')) and 0 < int(srv['port']) < 65536
    except Exception:
        return False


def mirror(url):
    """raw.githubusercontent 拉不动时走 jsDelivr 镜像。"""
    m = re.match(r'https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)', url)
    if not m:
        return None
    user, repo, ref, path = m.groups()
    return 'https://cdn.jsdelivr.net/gh/%s/%s@%s/%s' % (user, repo, ref, path)


def fetch(url):
    for attempt, target in enumerate([url, url, mirror(url)]):
        if not target:
            continue
        try:
            req = urllib.request.Request(target, headers={'User-Agent': 'Mozilla/5.0 node-collector'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode('utf-8', 'ignore')
        except Exception as e:
            if attempt == 0:
                print('  ! fetch retry %s: %s' % (target, e), flush=True)
    print('  ! fetch failed %s' % url, flush=True)
    return ''


def lines_from(raw):
    text = raw.strip()
    if not text:
        return []
    out = [l.strip() for l in text.splitlines() if l.strip()]
    if len(out) <= 2:
        dec = b64d(text)
        if dec:
            out = [l.strip() for l in dec.splitlines() if l.strip()]
    joined = []
    for l in out:
        if l.startswith(('ss://', 'vmess://', 'vless://', 'trojan://')):
            joined.append(l)
    return joined


def collect():
    sources = []
    path = os.path.join(ROOT, 'sources.txt')
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#'):
            sources.append(line)
    cand, seen = [], set()
    for src in sources:
        raw = fetch(src)
        got = 0
        for uri in lines_from(raw):
            ob = parse(uri)
            if not ob or not valid(ob):
                continue
            try:
                host, port = endpoint(ob)
            except Exception:
                continue
            if host in ('127.0.0.1', 'localhost', '0.0.0.0') or port == 0:
                continue
            key = (ob['protocol'], host.lower(), port, json.dumps(ob['settings'], sort_keys=True)[:80])
            if key in seen:
                continue
            seen.add(key)
            cand.append({'uri': uri, 'ob': ob, 'source': src})
            got += 1
        print('  %s -> +%d (total %d)' % (src.split('/')[-1] or src, got, len(cand)), flush=True)
        if len(cand) >= MAX_TOTAL * 3:
            break
    random.seed(7)
    random.shuffle(cand)
    return cand[:MAX_TOTAL]


def probe_batch(batch):
    """一个 xray 进程内，每个节点一个 inbound，返回每个节点的 HTTP 状态码。"""
    cfg = {'log': {'loglevel': 'none'}, 'inbounds': [], 'outbounds': [], 'routing': {'rules': []}}
    for j, item in enumerate(batch):
        cfg['inbounds'].append({'listen': '127.0.0.1', 'port': BASE_PORT + j, 'protocol': 'socks',
                                'settings': {'udp': False}, 'tag': 'in%d' % j})
        cfg['outbounds'].append(dict(item['ob'], tag='out%d' % j))
        cfg['routing']['rules'].append({'type': 'field', 'inboundTag': ['in%d' % j], 'outboundTag': 'out%d' % j})
    cfg['outbounds'].append({'protocol': 'freedom', 'tag': 'direct'})
    path = os.path.join(tempfile.gettempdir(), 'xr_collect.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False)
    proc = subprocess.Popen([XRAY, '-c', path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    if proc.poll() is not None:
        print('  ! xray config rejected, splitting (batch=%d)' % len(batch), flush=True)
        return None

    def one(j):
        cmd = ['curl', '-s', '-o', os.devnull, '-w', '%{http_code} %{time_total}', '--max-time', str(TIMEOUT),
               '-x', 'socks5h://127.0.0.1:%d' % (BASE_PORT + j), TARGET]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT + 3)
            parts = (r.stdout or '').strip().split()
            code = parts[0] if parts else '000'
            cost = float(parts[1]) if len(parts) > 1 else 0.0
            return code, cost
        except Exception:
            return '000', 0.0

    out = [('000', 0.0)] * len(batch)
    with ThreadPoolExecutor(max_workers=min(64, len(batch))) as ex:
        futs = {ex.submit(one, j): j for j in range(len(batch))}
        for f in as_completed(futs):
            out[futs[f]] = f.result()
    proc.kill()
    proc.wait()
    return out


def sweep(batch, alive):
    res = probe_batch(batch)
    if res is None:
        if len(batch) == 1:
            return
        mid = len(batch) // 2
        sweep(batch[:mid], alive)
        sweep(batch[mid:], alive)
        return
    for item, (code, cost) in zip(batch, res):
        if code in OK_CODES:
            item['code'] = code
            item['latency'] = round(cost * 1000)
            alive.append(item)


def main():
    os.makedirs(DOCS, exist_ok=True)
    print('采集订阅源……', flush=True)
    cand = collect()
    print('候选节点 %d 条，开始验活（目标 %s）' % (len(cand), TARGET), flush=True)
    alive, t0 = [], time.time()
    for start in range(0, len(cand), BATCH):
        try:
            sweep(cand[start:start + BATCH], alive)
        except Exception as e:
            print('  ! batch %d failed: %s' % (start, e), flush=True)
        print('  进度 %d/%d，存活 %d，用时 %ds' % (min(start + BATCH, len(cand)), len(cand), len(alive),
                                            int(time.time() - t0)), flush=True)

    # 二次复检，去掉一次性抖动
    alive.sort(key=lambda x: x.get('latency', 9999))
    second = []
    for start in range(0, min(len(alive), MAX_ALIVE * 2), BATCH):
        chunk = alive[start:start + BATCH]
        res = probe_batch(chunk)
        if res is None:
            continue
        for item, (code, cost) in zip(chunk, res):
            if code in OK_CODES:
                item['latency'] = round(cost * 1000)
                second.append(item)
    second.sort(key=lambda x: x.get('latency', 9999))
    final = second[:MAX_ALIVE]

    stamp = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    plain = '\n'.join(i['uri'] for i in final) + ('\n' if final else '')
    with open(os.path.join(DOCS, 'nodes.txt'), 'w', encoding='utf-8') as f:
        f.write(plain)
    with open(os.path.join(DOCS, 'sub.txt'), 'w', encoding='utf-8') as f:
        f.write(base64.b64encode(plain.encode('utf-8')).decode('utf-8'))
    with open(os.path.join(DOCS, 'sub_raw.txt'), 'w', encoding='utf-8') as f:
        f.write(plain)
    data = {'updated': stamp, 'target': TARGET, 'candidates': len(cand),
            'alive': len(alive), 'verified': len(final),
            'protocols': {}, 'nodes': []}
    for i in final:
        p = i['ob']['protocol']
        data['protocols'][p] = data['protocols'].get(p, 0) + 1
        try:
            host, port = endpoint(i['ob'])
        except Exception:
            host, port = '', 0
        data['nodes'].append({'protocol': p, 'host': host, 'port': port,
                              'latency': i.get('latency', 0), 'uri': i['uri']})
    with open(os.path.join(DOCS, 'data.json'), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print('完成：候选 %d，一次存活 %d，复检通过 %d，已写入 docs/' % (len(cand), len(alive), len(final)), flush=True)


if __name__ == '__main__':
    sys.exit(main())
