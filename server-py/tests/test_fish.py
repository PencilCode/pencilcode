#!/usr/bin/env python3
"""Exercise pencilpy.fish with ping / branch filter / script run requests.
Run:  python3 tests/test_fish.py"""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pencilpy import fish


def post(port, path, body, ctype):
    c = http.client.HTTPConnection('127.0.0.1', port)
    c.request('POST', path, body, {'Content-Type': ctype})
    r = c.getresponse()
    return r.status, r.read()


def main():
    d = tempfile.mkdtemp()
    marker = os.path.join(d, 'ran')
    script = os.path.join(d, 'go.sh')
    with open(script, 'w') as f:
        f.write('#!/bin/sh\ntouch %s\n' % marker)
    os.chmod(script, 0o755)
    config = {'token': 'sekrit', 'pull/x': {'script': script, 'branch': 'master'},
              'pull/many': {'script': script, 'branch': ['^refs/heads/a$', 'b$']},
              'port': 1}
    srv = ThreadingHTTPServer(('127.0.0.1', 0), fish.make_handler(config, d))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    form = lambda o: urllib.parse.urlencode({'payload': json.dumps(o)})
    fm = 'application/x-www-form-urlencoded'
    checks = [
        ('no token', post(port, '/pull/x', form({'ref': 'refs/heads/master'}), fm), 403),
        ('bad token', post(port, '/pull/x?token=no', '{}', 'application/json'), 403),
        ('unknown', post(port, '/pull/zzz?token=sekrit', '{}', 'application/json'), 404),
        ('port key', post(port, '/port?token=sekrit', '{}', 'application/json'), 404),
        ('ping', post(port, '/pull/x?token=sekrit', form({'zen': 'Hi.'}), fm), 200),
        ('no ref', post(port, '/pull/x?token=sekrit', form({'a': 1}), fm), 500),
        ('bad json', post(port, '/pull/x?token=sekrit', 'payload=%7B', fm), 500),
        ('skip', post(port, '/pull/x?token=sekrit', form({'ref': 'refs/heads/dev'}), fm), 200),
    ]
    ok = True
    for name, (status, _), want in checks:
        good = status == want
        ok &= good
        print('ok  ' if good else 'FAIL', name, status)
    if os.path.exists(marker):
        ok = False
        print('FAIL script ran on skipped/invalid requests')
    s, b = post(port, '/pull/x?token=sekrit', form({'zen': 'Hi.'}), fm)
    ok &= b == b'Hi.'
    s, _ = post(port, '/pull/x?token=sekrit', json.dumps({'ref': 'refs/heads/master'}), 'application/json')
    time.sleep(0.5)
    ran = os.path.exists(marker)
    print('ok  ' if ran and s == 200 else 'FAIL', 'script run (json)', s)
    ok &= ran and s == 200
    os.remove(marker)
    s, _ = post(port, '/pull/many?token=sekrit', form({'ref': 'refs/heads/b'}), fm)
    time.sleep(0.5)
    ran = os.path.exists(marker)
    print('ok  ' if ran and s == 200 else 'FAIL', 'script run (list, form)', s)
    ok &= ran
    print('fish tests:', 'passed' if ok else 'FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
