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
            uid = str(v['users'][0].get('id') or '').strip()
            if len(uid) == 32 and '-' not in uid:
                uid = '-'.join([uid[:8], uid[8:12], uid[12:16], uid[16:20], uid[20:]])
                v['users'][0]['id'] = uid
            try:
                import uuid as _uuid
                _uuid.UUID(uid)
            except Exception:
                return False
            return bool(v.get('address')) and 0 < int(v['port']) < 65536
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
    if not url.startswith('http'):
        try:
            with open(url, encoding='utf-8', errors='ignore') as f:
                return f.read()
        except Exception as e:
            print('  ! local read failed %s: %s' % (url, e), flush=True)
            return ''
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
    path = os.environ.get('SOURCES_FILE') or os.path.join(ROOT, 'sources.txt')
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
    random.seed(int(os.environ.get('RAND_SEED', '7')))
    random.shuffle(cand)
    return cand[:MAX_TOTAL]


def build_cfg(batch):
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
    return path


def cfg_ok(path):
    try:
        r = subprocess.run([XRAY, '-test', '-c', path], capture_output=True, text=True, timeout=25)
    except Exception:
        return False, 'test timeout'
    if r.returncode == 0:
        return True, ''
    out = (r.stdout or '') + (r.stderr or '')
    return False, out.strip().splitlines()[-1][:160] if out.strip() else 'unknown'


def validate(batch, bad_log):
    """只用 -test 递归筛掉会让整批配置失败的问题节点，不启动服务。"""
    ok, msg = cfg_ok(build_cfg(batch))
    if ok:
        return batch
    if len(batch) == 1:
        if bad_log is not None:
            bad_log.append((batch[0].get('uri', '')[:60], msg))
            print('  x bad node: %s' % msg, flush=True)
        return []
    mid = len(batch) // 2
    return validate(batch[:mid], bad_log) + validate(batch[mid:], bad_log)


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
    # 先用 -test 预检，比启动进程再发现被拒快得多，避免二分风暴耗时
    try:
        chk = subprocess.run([XRAY, '-test', '-c', path], capture_output=True, timeout=20)
    except Exception:
        chk = None
    if chk is not None and chk.returncode != 0:
        print('  ! xray config rejected, splitting (batch=%d)' % len(batch), flush=True)
        return None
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


def tcp_filter(cand):
    """先用 TCP 握手筛掉根本连不上的主机，省掉大量无效拨测。"""
    import socket

    def one(item):
        try:
            host, port = endpoint(item['ob'])
            s = socket.create_connection((host, int(port)), timeout=4)
            s.close()
            return True
        except Exception:
            return False

    out = []
    with ThreadPoolExecutor(max_workers=128) as ex:
        futs = {ex.submit(one, it): it for it in cand}
        for f in as_completed(futs):
            if f.result():
                out.append(futs[f])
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


def yq(v):
    """YAML 标量引号处理。"""
    s = str(v)
    if s == '':
        return '""'
    if re.match(r'^[A-Za-z0-9_.@/\-]+$', s):
        return s
    return '"%s"' % s.replace('\\', '\\\\').replace('"', '\\"')


def clash_proxy(item, idx):
    ob = item['ob']
    p = ob['protocol']
    st = ob.get('streamSettings', {}) or {}
    host, port = endpoint(ob)
    name = '%02d-%s-%s:%d' % (idx, p.upper(), host, port)
    base = {'name': name, 'type': {'shadowsocks': 'ss', 'vmess': 'vmess', 'vless': 'vless', 'trojan': 'trojan'}[p],
            'server': host, 'port': port, 'udp': True}
    net = st.get('network') or 'tcp'
    if p == 'shadowsocks':
        srv = ob['settings']['servers'][0]
        base.update({'cipher': srv['method'], 'password': srv['password']})
        return base
    if p in ('vmess', 'vless'):
        u = ob['settings']['vnext'][0]['users'][0]
        base['uuid'] = u['id']
        if p == 'vmess':
            base['alterId'] = int(u.get('alterId') or 0)
            base['cipher'] = 'auto'
        elif u.get('flow'):
            base['flow'] = u['flow']
    else:
        base['password'] = ob['settings']['servers'][0]['password']
    tls = st.get('security') == 'tls'
    sni = (st.get('tlsSettings') or {}).get('serverName') or ''
    base['network'] = net
    if tls:
        base['tls'] = True
        if sni and sni != host:
            base['servername'] = sni
    if net == 'ws':
        ws = st.get('wsSettings') or {}
        opts = {'path': ws.get('path') or '/'}
        h = (ws.get('headers') or {}).get('Host')
        if h:
            opts['headers'] = {'Host': h}
        base['ws-opts'] = opts
    elif net == 'grpc':
        base['grpc-opts'] = {'grpc-service-name': (st.get('grpcSettings') or {}).get('serviceName') or ''}
    if p == 'trojan' and sni:
        base['sni'] = sni
    return base


def write_clash(final, stamp):
    """生成 Clash / Clash Verge / mihomo 可直接导入的 YAML 订阅。"""
    proxies = [clash_proxy(it, i + 1) for i, it in enumerate(final)]
    if not proxies:
        proxies = [{'name': 'DIRECT-FALLBACK', 'type': 'ss', 'server': '127.0.0.1', 'port': 1,
                    'cipher': 'aes-128-gcm', 'password': 'x'}]
    names = [p['name'] for p in proxies]
    L = ['# nodesub / Clash Verge · mihomo 订阅', '# updated %s' % stamp, '',
         'mixed-port: 7890', 'allow-lan: false', 'mode: rule', 'log-level: info',
         'unified-delay: true', 'tcp-concurrent: true', '',
         'proxies:']
    for pr in proxies:
        L.append('  - name: %s' % yq(pr['name']))
        for k in ('type', 'server', 'port', 'cipher', 'password', 'uuid', 'alterId', 'flow', 'udp',
                  'tls', 'servername', 'sni', 'network'):
            if k not in pr:
                continue
            v = pr[k]
            if isinstance(v, bool):
                L.append('    %s: %s' % (k, 'true' if v else 'false'))
            elif isinstance(v, int):
                L.append('    %s: %d' % (k, v))
            else:
                L.append('    %s: %s' % (k, yq(v)))
        if 'ws-opts' in pr:
            o = pr['ws-opts']
            L.append('    ws-opts:')
            L.append('      path: %s' % yq(o.get('path') or '/'))
            if o.get('headers'):
                L.append('      headers:')
                for hk, hv in o['headers'].items():
                    L.append('        %s: %s' % (hk, yq(hv)))
        if 'grpc-opts' in pr:
            L.append('    grpc-opts:')
            L.append('      grpc-service-name: %s' % yq(pr['grpc-opts']['grpc-service-name']))
    L += (['', 'proxy-groups:',
           '  - name: PROXY', '    type: select', '    proxies:',
           '      - 自动选择', '      - DIRECT'] + ['      - %s' % yq(n) for n in names] +
          ['  - name: 自动选择', '    type: url-test', '    url: http://www.gstatic.com/generate_204',
           '    interval: 300', '    tolerance: 50', '    proxies:'] + ['      - %s' % yq(n) for n in names] +
          ['', 'rules:', '  - MATCH,PROXY', ''])
    p = os.path.join(DOCS, 'clash.yaml')
    with open(p, 'w', encoding='utf-8') as f:
        f.write('\n'.join(L))
    # 同时提供 base64 版，兼容部分客户端把 clash 订阅当普通链接解析
    return p


def emit(final, cand_count, alive_count, upload=False):
    """把结果写入 docs/；upload=True 时立刻推到 GitHub（断线也不丢已找到的节点）。"""
    # 同一主机:端口只保留一条（不同订阅源的备注可能不同）
    uniq, seen = [], set()
    for it in final:
        try:
            host, port = endpoint(it['ob'])
        except Exception:
            continue
        key = (host.lower(), port)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    final = uniq
    stamp = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    plain = '\n'.join(i['uri'] for i in final) + ('\n' if final else '')
    with open(os.path.join(DOCS, 'nodes.txt'), 'w', encoding='utf-8') as f:
        f.write(plain)
    with open(os.path.join(DOCS, 'sub.txt'), 'w', encoding='utf-8') as f:
        f.write(base64.b64encode(plain.encode('utf-8')).decode('utf-8'))
    with open(os.path.join(DOCS, 'sub_raw.txt'), 'w', encoding='utf-8') as f:
        f.write(plain)
    write_clash(final, stamp)
    data = {'updated': stamp, 'target': TARGET, 'candidates': cand_count,
            'alive': alive_count, 'verified': len(final),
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
    if upload and os.environ.get('UPLOAD', '0') == '1':
        up = os.path.join(ROOT, 'upload_docs.py')
        if os.path.exists(up):
            try:
                subprocess.run([sys.executable, up], cwd=ROOT, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=180)
            except Exception as e:
                print('  ! upload failed: %s' % e, flush=True)


def main():
    os.makedirs(DOCS, exist_ok=True)
    print('采集订阅源……', flush=True)
    cand = collect()
    print('候选节点 %d 条，开始验活（目标 %s）' % (len(cand), TARGET), flush=True)
    if os.environ.get('TCP_FILTER', '1') == '1':
        cand = tcp_filter(cand)
        print('TCP 可达 %d 条，进入协议拨测' % len(cand), flush=True)
    alive, t0 = [], time.time()
    # 把上一轮已验证的节点当种子，避免新一轮颗粒无收时把能用的节点冲掉
    seed_path = os.path.join(DOCS, 'nodes.txt')
    if os.path.exists(seed_path):
        for line in open(seed_path, encoding='utf-8'):
            uri = line.strip()
            if not uri:
                continue
            ob = parse(uri)
            if ob and valid(ob):
                alive.append({'uri': uri, 'ob': ob, 'latency': 999, 'seed': True})
    if alive:
        print('沿用上一轮已验证节点 %d 条作为种子' % len(alive), flush=True)
    bad_log = []
    pushed = 0
    for start in range(0, len(cand), BATCH):
        try:
            chunk = validate(cand[start:start + BATCH], bad_log)
            if chunk:
                sweep(chunk, alive)
        except Exception as e:
            print('  ! batch %d failed: %s' % (start, e), flush=True)
        if len(alive) > pushed:
            alive.sort(key=lambda x: x.get('latency', 9999))
            emit(alive[:MAX_ALIVE], len(cand), len(alive), upload=True)
            pushed = len(alive)
            print('  ↑ 已上线 %d 条' % min(pushed, MAX_ALIVE), flush=True)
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
    final = (second or alive)[:MAX_ALIVE]
    emit(final, len(cand), len(alive), upload=True)
    print('完成：候选 %d，一次存活 %d，复检通过 %d，已写入 docs/' % (len(cand), len(alive), len(final)), flush=True)


if __name__ == '__main__':
    sys.exit(main())
