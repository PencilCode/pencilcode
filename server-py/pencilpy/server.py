"""Entry points: a stdlib threaded HTTP server (also used by the replay
harness) and a WSGI callable for gunicorn/uwsgi.

    python3 -m pencilpy.server --datadir D --cachedir C --port 8816
    gunicorn 'pencilpy.server:wsgi_app()'      # reads PENCIL_DATADIR/CACHEDIR
"""
import argparse
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .app import App, Config
from .httpx import Request, STATUS_TEXT


def _write(handler, res):
    handler.send_response_only(res.status, STATUS_TEXT.get(res.status, ''))
    names = set(h[0].lower() for h in res.headers)
    for k, v in res.headers:
        handler.send_header(k, v)
    if 'content-length' not in names and res.status not in (204, 304):
        handler.send_header('Content-Length', str(len(res.body)))
    handler.send_header('Connection', 'close')
    handler.end_headers()
    if handler.command != 'HEAD' and res.status not in (204, 304):
        handler.wfile.write(res.body)


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def _serve(self):
            n = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(n) if n and n <= 11 * 1024 * 1024 else b''
            headers = {k.lower(): v for k, v in self.headers.items()}
            req = Request(self.command, self.path, headers, body)
            res = app.handle(req)
            _write(self, res)

        do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = \
            do_PATCH = _serve

        def log_message(self, fmt, *args):
            sys.stderr.write('%s %s\n' % (self.command, self.path))
    return Handler


def serve(datadir, cachedir, port, host='127.0.0.1'):
    os.umask(0o002)
    app = App(Config(datadir, cachedir))
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    srv.serve_forever()


def wsgi_app():
    os.umask(0o002)
    app = App(Config(os.environ.get('PENCIL_DATADIR', '/srv/pencilcode.net/data'),
                     os.environ.get('PENCIL_CACHEDIR', '/srv/pencilcode.net/cache')))

    def application(environ, start_response):
        # The original path is needed (Node never decodes it): prefer the
        # server's raw request URI.
        target = (environ.get('RAW_URI') or environ.get('REQUEST_URI') or
                  (environ.get('PATH_INFO', '') +
                   ('?' + environ['QUERY_STRING'] if environ.get('QUERY_STRING') else '')))
        headers = {}
        for k, v in environ.items():
            if k.startswith('HTTP_'):
                headers[k[5:].replace('_', '-').lower()] = v
        if environ.get('CONTENT_TYPE'):
            headers['content-type'] = environ['CONTENT_TYPE']
        if environ.get('CONTENT_LENGTH'):
            headers['content-length'] = environ['CONTENT_LENGTH']
        n = int(environ.get('CONTENT_LENGTH') or 0)
        body = environ['wsgi.input'].read(n) if 0 < n <= 11 * 1024 * 1024 else b''
        res = app.handle(Request(environ['REQUEST_METHOD'], target, headers, body))
        out = [(k, v) for k, v in res.headers]
        start_response('%d %s' % (res.status, STATUS_TEXT.get(res.status, '')), out)
        return [b'' if environ['REQUEST_METHOD'] == 'HEAD' else res.body]
    return application


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--datadir', required=True)
    ap.add_argument('--cachedir', required=True)
    ap.add_argument('--port', type=int, default=8816)
    a = ap.parse_args()
    serve(a.datadir, a.cachedir, a.port)
