#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""节点订阅采集技能入口（零第三方依赖，适用于 Muse / Altare 等无 root Linux 沙箱）。

用法：
  python3 run.py collect          # 跑一轮采集，输出汇总 JSON
  python3 run.py status           # 只看当前 docs/ 里的结果摘要
  python3 run.py serve --port 8787        # 先采集，再用内置 http.server 暴露 docs/
  python3 run.py loop --port 8787 --interval 21600   # 后台常驻：网页 + 定时采集
"""
import argparse
import json
import os
import platform
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, 'docs')
XRAY = os.path.join(ROOT, 'xray', 'xray')

XRAY_URLS = {
    'x86_64': [
        'https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip',
        'https://ghfast.top/https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip',
    ],
    'aarch64': [
        'https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-arm64-v8a.zip',
        'https://ghfast.top/https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-arm64-v8a.zip',
    ],
    'armv7l': [
        'https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-arm32-v7a.zip',
    ],
}


def ensure_xray():
    """确保有可执行的 xray：优先项目目录内，其次 PATH，否则自动下载。"""
    if os.path.isfile(XRAY) and os.access(XRAY, os.X_OK):
        return XRAY
    for cand in ('/usr/local/bin/xray', '/usr/bin/xray'):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    machine = platform.machine().lower()
    urls = XRAY_URLS.get(machine) or XRAY_URLS['x86_64']
    os.makedirs(os.path.join(ROOT, 'xray'), exist_ok=True)
    tmp_zip = os.path.join(ROOT, 'xray', 'xray.zip')
    last_err = None
    for url in urls:
        try:
            print('==> 下载 xray-core: %s' % url, flush=True)
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp_zip, 'wb') as f:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
            if os.path.getsize(tmp_zip) < 100000:
                raise RuntimeError('下载文件过小，可能被拦截')
            with zipfile.ZipFile(tmp_zip) as z:
                for name in z.namelist():
                    if name == 'xray':
                        with z.open(name) as src, open(XRAY, 'wb') as dst:
                            dst.write(src.read())
                        break
            os.chmod(XRAY, os.stat(XRAY).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
            if os.path.isfile(XRAY) and os.access(XRAY, os.X_OK):
                return XRAY
        except Exception as e:  # noqa: BLE001
            last_err = e
            print('  ! 下载失败: %s' % e, flush=True)
    raise SystemExit('无法准备 xray-core：%s' % last_err)


def env_with_xray():
    env = os.environ.copy()
    env.setdefault('XRAY_BIN', ensure_xray())
    env.setdefault('MAX_TOTAL', '9000')
    env.setdefault('MAX_ALIVE', '200')
    env.setdefault('BATCH', '200')
    env.setdefault('TEST_TIMEOUT', '4')
    return env


def run_collect():
    env = env_with_xray()
    os.makedirs(DOCS, exist_ok=True)
    script = os.path.join(ROOT, 'scripts', 'collect.py')
    print('==> 开始采集（预计 5~10 分钟）...', flush=True)
    t0 = time.time()
    rc = subprocess.call([sys.executable, script], cwd=ROOT, env=env)
    summary = read_summary()
    summary['exit_code'] = rc
    summary['elapsed_sec'] = int(time.time() - t0)
    summary['docs_dir'] = DOCS
    summary['files'] = sorted(os.listdir(DOCS)) if os.path.isdir(DOCS) else []
    print('==> 采集结束：' + json.dumps(summary, ensure_ascii=False), flush=True)
    return rc, summary


def read_summary():
    p = os.path.join(DOCS, 'data.json')
    if not os.path.isfile(p):
        return {'verified': 0, 'note': '还没有采集结果'}
    try:
        d = json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return {'verified': 0, 'note': 'data.json 读取失败'}
    return {
        'updated': d.get('updated', ''),
        'candidates': d.get('candidates', 0),
        'alive': d.get('alive', 0),
        'verified': d.get('verified', 0),
        'protocols': d.get('protocols', {}),
        'sources': count_sources(),
        'subscription_file': os.path.join(DOCS, 'sub.txt'),
        'clash_file': os.path.join(DOCS, 'clash.yaml'),
        'nodes_file': os.path.join(DOCS, 'nodes.txt'),
        'data_file': os.path.join(DOCS, 'data.json'),
        
    }


def count_sources():
    p = os.path.join(ROOT, 'sources.txt')
    if not os.path.isfile(p):
        return 0
    return len([l for l in open(p, encoding='utf-8') if l.strip() and not l.strip().startswith('#')])


def serve(port):
    os.makedirs(DOCS, exist_ok=True)
    cmd = [sys.executable, '-m', 'http.server', str(port), '--directory', DOCS, '--bind', '0.0.0.0']
    return subprocess.Popen(cmd, cwd=ROOT)


def main():
    ap = argparse.ArgumentParser(description='节点订阅采集技能')
    sub = ap.add_subparsers(dest='cmd')
    sub.add_parser('collect')
    sub.add_parser('status')
    sub.add_parser('prepare')
    s1 = sub.add_parser('serve')
    s1.add_argument('--port', type=int, default=int(os.environ.get('PORT', '8787')))
    s1.add_argument('--no-collect', action='store_true')
    s2 = sub.add_parser('loop')
    s2.add_argument('--port', type=int, default=int(os.environ.get('PORT', '8787')))
    s2.add_argument('--interval', type=int, default=int(os.environ.get('INTERVAL', '21600')))
    s2.add_argument('--no-collect', action='store_true')
    a = ap.parse_args()

    if a.cmd == 'prepare':
        print(ensure_xray())
        return 0
    if a.cmd == 'status':
        print(json.dumps(read_summary(), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == 'collect':
        rc, _ = run_collect()
        return rc
    if a.cmd == 'serve':
        if not a.no_collect:
            run_collect()
        print('==> 网页看板/订阅：http://0.0.0.0:%d/  (sub.txt / clash.yaml / data.json)' % a.port, flush=True)
        serve(a.port).wait()
        return 0
    if a.cmd == 'loop':
        # 适合 nohup 后台运行；无 systemd 也能用
        logdir = os.path.join(ROOT, 'logs')
        os.makedirs(logdir, exist_ok=True)
        web = serve(a.port)
        try:
            while True:
                try:
                    run_collect()
                except Exception as e:  # noqa: BLE001
                    print('  ! 采集异常: %s' % e, flush=True)
                time.sleep(a.interval)
        finally:
            web.terminate()
        return 0
    ap.print_help()
    return 1


if __name__ == '__main__':
    sys.exit(main())