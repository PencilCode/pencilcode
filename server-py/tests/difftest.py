#!/usr/bin/env python3
"""Replay the same requests against the Node 6 reference and the Python
backend, each on its own copy of the data, and diff status, headers, body and
the resulting file trees.

    python3 tests/difftest.py --pristine DIR --node-bin NODE --ref-dir REF \
        [--scenario basic|all] [--limit N] [-v]
"""
import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

IGNORE_HEADERS = {'date', 'connection', 'keep-alive', 'transfer-encoding',
                  'content-length'}


def send(port, method, host, target, form=None, headers=None):
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    c.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
    c.putheader('Host', host)
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode('utf-8')
        c.putheader('Content-Type', 'application/x-www-form-urlencoded')
        c.putheader('Content-Length', str(len(body)))
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    hdrs = [(k.lower(), v) for k, v in r.getheaders()]
    c.close()
    return r.status, hdrs, data


def tree(root):
    out = {}
    for d, dirs, files in os.walk(root):
        dirs.sort()
        rel = os.path.relpath(d, root)
        out[rel + '/'] = None
        for f in files:
            p = os.path.join(d, f)
            if os.path.islink(p):
                out[os.path.join(rel, f)] = 'link'
                continue
            with open(p, 'rb') as fh:
                out[os.path.join(rel, f)] = hashlib.sha1(fh.read()).hexdigest()
    return out


VOLATILE = re.compile(rb'"(?:age|rebuildMs)":\d+,?')


def normalize(path, status, hdrs, body):
    hdrs = [(k, v) for k, v in hdrs if k not in IGNORE_HEADERS]
    if any(k == 'last-modified' for k, v in hdrs):
        hdrs = [(k, v) for k, v in hdrs if k not in ('etag', 'last-modified')]
    if b'"mtime":' in body or b'"newer":' in body:
        body = re.sub(rb'"(mtime|newer)":\d{13}', rb'"\1":T', body)
        hdrs = [(k, v) for k, v in hdrs if k != 'etag']
    if b'@D' in body:
        hdrs = [(k, v) for k, v in hdrs if k != 'etag']
    if b'"rebuildMs"' in body:
        body = VOLATILE.sub(b'', body)
        hdrs = [(k, v) for k, v in hdrs if k != 'etag']
    return status, hdrs, body


def wait_port(port):
    for _ in range(100):
        try:
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
            c.request('GET', '/log/', headers={'Host': 'a.pencilcode.net'})
            c.getresponse().read()
            return True
        except OSError:
            time.sleep(0.1)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pristine', required=True)
    ap.add_argument('--node-bin', required=True)
    ap.add_argument('--ref-dir', required=True)
    ap.add_argument('--work', required=True)
    ap.add_argument('--scenario', default='basic')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--skip-fresh', action='store_true')
    ap.add_argument('-v', action='store_true')
    a = ap.parse_args()

    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    ref_data = os.path.join(work, 'ref-data')
    py_data = os.path.join(work, 'py-data')
    ref_cache = os.path.join(work, 'ref-cache')
    py_cache = os.path.join(work, 'py-cache')
    if not a.skip_fresh:
        for d in (ref_data, py_data, ref_cache, py_cache):
            shutil.rmtree(d, ignore_errors=True)
        subprocess.check_call(['cp', '-Rp', a.pristine, ref_data])
        subprocess.check_call(['cp', '-Rp', a.pristine, py_data])
        os.makedirs(ref_cache)
        os.makedirs(py_cache)

    cfg = {'dirs': {'datadir': ref_data, 'cachedir': ref_cache},
           'compactjson': True, 'umask': '002', 'useHttps': False}
    with open(os.path.join(a.ref_dir, 'server/config/harness.json'), 'w') as f:
        json.dump(cfg, f)
    env = dict(os.environ, NODE_ENV='harness', PORT='18816')
    ref = subprocess.Popen([a.node_bin, 'server/server.js'], cwd=a.ref_dir,
                           env=env, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    py = subprocess.Popen([sys.executable, '-m', 'pencilpy.server',
                           '--datadir', py_data, '--cachedir', py_cache,
                           '--port', '18817'],
                          cwd=os.path.dirname(HERE), stdout=subprocess.DEVNULL)
    try:
        if not (wait_port(18816) and wait_port(18817)):
            print('servers did not start')
            return 2
        sys.path.insert(0, HERE)
        import scenarios
        reqs = scenarios.build(a.scenario, ref_data)
        if a.limit:
            reqs = reqs[:a.limit]
        bad = 0
        for i, r in enumerate(reqs):
            name, method, host, target, form, hdrs = r
            ra = send(18816, method, host, target, form, hdrs)
            pa = send(18817, method, host, target, form, hdrs)
            ra = (ra[0], ra[1], ra[2].replace(ref_data.encode(), b'@D'))
            pa = (pa[0], pa[1], pa[2].replace(py_data.encode(), b'@D'))
            na = normalize(target, *ra)
            nb = normalize(target, *pa)
            if na != nb:
                bad += 1
                print('DIFF %d %s %s %s %s' % (i, name, method, host, target))
                if na[0] != nb[0]:
                    print('  status node=%s py=%s' % (na[0], nb[0]))
                if na[1] != nb[1]:
                    print('  node headers:', na[1])
                    print('  py   headers:', nb[1])
                if na[2] != nb[2]:
                    print('  node body:', na[2][:300])
                    print('  py   body:', nb[2][:300])
            elif a.v:
                print('ok   %d %s -> %s %s' % (i, name, na[0], na[2][:110]))
        tr, tp = tree(ref_data), tree(py_data)
        tdiff = [k for k in sorted(set(tr) | set(tp)) if tr.get(k) != tp.get(k)]
        for k in tdiff[:50]:
            print('TREE', k, tr.get(k), tp.get(k))
        print('%d requests, %d response diffs, %d tree diffs' %
              (len(reqs), bad, len(tdiff)))
        return 1 if bad or tdiff else 0
    finally:
        for p in (ref, py):
            p.send_signal(signal.SIGTERM)
        for p in (ref, py):
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == '__main__':
    sys.exit(main())
