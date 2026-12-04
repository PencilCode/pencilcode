#!/usr/bin/env python3
"""Tests that saves and keys stay inside the owner's directory.
Run:  python3 tests/test_path_safety.py"""
import os
import shutil
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pencilpy.app import App, Config
from pencilpy.httpx import Request


def snapshot(root):
    out = {}
    for d, _, files in os.walk(root):
        out[d] = None
        for f in files:
            with open(os.path.join(d, f), 'rb') as fh:
                out[os.path.join(d, f)] = fh.read()
    return out


def post(app, user, target, **form):
    body = urllib.parse.urlencode(form).encode()
    h = {'host': user + '.pencilcode.net',
         'content-type': 'application/x-www-form-urlencoded'}
    return app.handle(Request('POST', target, h, body))


def main():
    tmp = tempfile.mkdtemp()
    try:
        data = os.path.join(tmp, 'data')
        os.makedirs(os.path.join(data, 'other', '.key'))
        with open(os.path.join(data, 'other', 'prog'), 'w') as f:
            f.write('precious')
        open(os.path.join(data, 'other', '.key', 'ksecret'), 'w').close()
        os.makedirs(os.path.join(data, 'mine'))
        with open(os.path.join(data, 'mine', 'mine'), 'w') as f:
            f.write('mine')
        app = App(Config(data, os.path.join(tmp, 'cache')))
        before = snapshot(data)
        failures = []

        def expect_unchanged(label, res):
            if snapshot(data) != before:
                failures.append(label + ': data tree changed: ' +
                                res.body.decode()[:100])
            else:
                print('ok  ', label, res.body.decode()[:70])

        # keys stay inside .key/
        for newkey in ('/../../../other/prog', '/../x', 'a/b', '/'):
            r = post(app, 'mine', '/save/', mode='setkey', data=newkey)
            expect_unchanged('setkey ' + newkey, r)
        # file names stay inside the owner's directory
        r = post(app, 'mine', '/save/', data='changed',
                 file='../other/prog')
        expect_unchanged('file=../other/prog', r)
        r = post(app, 'mine', '/save/', file='../other')
        expect_unchanged('remove ../other', r)
        r = post(app, 'mine', '/save/../other/prog', data='changed')
        expect_unchanged('url ..', r)
        r = post(app, 'mine', '/save/', file='../other/prog',
                 data='x', key='secret')
        expect_unchanged('file=../other with mine key', r)
        # ordinary saves still work
        r = post(app, 'mine', '/save/ok', data='fine')
        assert b'"saved":"/mine/ok"' in r.body, r.body
        r = post(app, 'mine', '/save/', file='sub/../ok2', data='fine')
        assert b'"saved":"/mine/ok2"' in r.body, r.body
        r = post(app, 'other', '/save/prog', data='new', key='secret')
        assert b'"saved":"/other/prog"' in r.body, r.body
        r = post(app, 'mine', '/save/', mode='setkey', data='goodkey')
        assert b'"keyset":"mine"' in r.body, r.body
        for f in failures:
            print('FAIL', f)
        print('path safety tests: %s' % ('FAILED' if failures else 'passed'))
        return 1 if failures else 0
    finally:
        shutil.rmtree(tmp)


if __name__ == '__main__':
    sys.exit(main())
