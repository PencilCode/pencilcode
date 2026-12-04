"""A GitHub push-webhook listener (replaces the Node `git-fish` service).

Configuration is the same JSON file as before:

    {"port": 6174, "token": "<secret>",
     "pull/blog": {"script": "/srv/fish/blog/admin/fish.sh", "branch": "master"}}

POST /<endpoint>?token=<secret> with a GitHub push payload (JSON, or a
form field named payload) runs the endpoint's script, detached, when the pushed
ref matches `branch` (a regular expression, or a list of them).  A GitHub ping
(a payload with "zen") is answered with the zen text.

Unlike the Node version, a missing `token` in the configuration is an error
rather than "anything is allowed".

    python3 -m pencilpy.fish --config config.json
"""
import argparse
import hmac
import json
import os
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

MAX_BODY = 25 * 1024 * 1024


def make_handler(config, base_dir):
    token = config.get('token')

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.0'

        def reply(self, status, body=b'', ctype='text/plain'):
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            given = (q.get('token') or [''])[0]
            if not hmac.compare_digest(given.encode(), str(token).encode()):
                sys.stderr.write('Forbidden request: %s\n' % self.path.split('?')[0])
                return self.reply(403, b'Forbidden 403\n')
            endpoint = unquote(u.path)
            if endpoint.startswith('/'):
                endpoint = endpoint[1:]
            entry = config.get(endpoint)
            if not isinstance(entry, dict):
                return self.reply(404, b'File Not Found 404\n')
            n = int(self.headers.get('Content-Length') or 0)
            if n > MAX_BODY:
                return self.reply(413, b'Too Large\n')
            raw = self.rfile.read(n).decode('utf-8', 'replace')
            try:
                if self.headers.get('Content-Type') == 'application/json':
                    body = json.loads(raw)
                else:
                    form = parse_qs(raw, keep_blank_values=True)
                    body = json.loads((form.get('payload') or ['null'])[0])
            except ValueError:
                return self.reply(500, b'Application Error 500\n')
            if not isinstance(body, dict):
                return self.reply(500, b'Application Error 500\n')
            if body.get('zen'):
                hook = body.get('hook')
                sys.stderr.write('Got ping from %s: %s\n' % (
                    hook.get('url') if isinstance(hook, dict) else None,
                    body['zen']))
                return self.reply(200, str(body['zen']).encode())
            ref = body.get('ref') or body.get('branch')
            if not isinstance(ref, str):
                sys.stderr.write('Invalid post\n')
                return self.reply(500, b'Application Error 500\n')
            branch = entry.get('branch')
            if branch:
                pats = branch if isinstance(branch, list) else [branch]
                if not any(re.search(p, ref) for p in pats):
                    sys.stderr.write('Skipping request: %s does not match %s\n'
                                     % (ref, branch))
                    return self.reply(200)
            script = entry.get('script')
            if script:
                path = os.path.normpath(os.path.join(base_dir, script))
                sys.stderr.write('Running: %s\n' % path)
                subprocess.Popen([path], start_new_session=True)
                return self.reply(200)
            self.reply(200)

        def do_GET(self):
            sys.stderr.write('Forbidden request: %s\n' % self.path.split('?')[0])
            self.reply(403, b'Forbidden 403\n')

        do_PUT = do_DELETE = do_HEAD = do_GET

        def log_message(self, fmt, *args):
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='config.json')
    ap.add_argument('--port', type=int)
    ap.add_argument('--bind', default='127.0.0.1')
    a = ap.parse_args()
    with open(a.config) as f:
        config = json.load(f)
    if not config.get('token'):
        sys.exit('fish: the configuration needs a "token"')
    port = a.port or int(config.get('port') or 8000)
    handler = make_handler(config, os.getcwd())
    ThreadingHTTPServer((a.bind, port), handler).serve_forever()


if __name__ == '__main__':
    main()
