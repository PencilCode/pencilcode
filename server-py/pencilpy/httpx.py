"""The small slice of Express 4.16 / Node http behavior the backend relies
on: request parsing, res.send / res.json / res.jsonp / res.redirect, ETag and
freshness, content-type charset handling."""
import hashlib
import base64
import re
from email.utils import formatdate
from urllib.parse import unquote_to_bytes

from . import jsrt
from .jsrt import JSError, utf8

STATUS_TEXT = {
    200: 'OK', 302: 'Redirect', 204: 'No Content', 301: 'Moved Permanently', 304: 'Not Modified',
    400: 'Bad Request', 403: 'Forbidden', 404: 'Not Found',
    413: 'Payload Too Large', 416: 'Range Not Satisfiable',
    500: 'Internal Server Error',
}


# --------------------------------------------------------------- requests

def parse_form(s):
    """querystring.parse / qs.parse for flat keys.  Repeated keys keep the
    first value (the original would produce an array)."""
    out = {}
    for part in s.split('&'):
        if part == '':
            continue
        k, eq, v = part.partition('=')
        k = _decode_component(k)
        v = _decode_component(v)
        if k not in out:
            out[k] = v
    return out


def _decode_component(s):
    return unquote_to_bytes(s.replace('+', ' ')).decode('utf-8', 'replace')


class Request(object):
    def __init__(self, method, target, headers, body=b''):
        self.method = method.upper()
        self.url = target
        # headers: dict with lower-case names
        self.headers = headers
        self.body_bytes = body
        path, _, query = target.partition('?')
        self.path = path
        self.rel_path = path
        self.query_string = query
        self._query = None
        self._body = None
        self.locals = {}

    def get(self, name):
        return self.headers.get(name.lower())

    @property
    def query(self):
        if self._query is None:
            self._query = parse_form(self.query_string)
        return self._query

    @property
    def body(self):
        if self._body is None:
            self._body = {}
            ctype = (self.get('content-type') or '').split(';')[0].strip().lower()
            if ctype == 'application/x-www-form-urlencoded' and self.body_bytes:
                self._body = parse_form(self.body_bytes.decode('utf-8', 'replace'))
        return self._body

    @property
    def hostname(self):
        host = self.get('host')
        if not host:
            return None
        offset = host.index(']') + 1 if host[0] == '[' else 0
        i = host.find(':', offset)
        return host[:i] if i != -1 else host

    def param(self, name, default=None):
        """utils.param: query string first, then body, then default."""
        result = self.query.get(name)
        if result is None:
            result = self.body.get(name)
        if result is None:
            result = default
        return result


# -------------------------------------------------------------- responses

_TOKEN = r"[!#$%&'*+\-.0-9A-Z^_`a-z|~]+"
_TYPE_RE = re.compile('^' + _TOKEN + '/' + _TOKEN + r'\Z')
_PARAM_RE = re.compile(r'\s*;\s*(' + _TOKEN + r')\s*=\s*'
                       r'("(?:[^"\\]|\\.)*"|' + _TOKEN + r')\s*')


def set_charset(ctype, charset='utf-8'):
    """Express setCharset(type, 'utf-8') via content-type parse/format."""
    head, sep, rest = ctype.partition(';')
    mtype = head.strip().lower()
    if not _TYPE_RE.match(mtype):
        raise JSError('invalid media type', 'TypeError')
    params = {}
    pos = 0
    rest = sep + rest
    while pos < len(rest):
        m = _PARAM_RE.match(rest, pos)
        if not m:
            raise JSError('invalid parameter format', 'TypeError')
        pos = m.end()
        val = m.group(2)
        if val[0] == '"':
            val = re.sub(r'\\(.)', r'\1', val[1:-1])
        params[m.group(1).lower()] = val
    params['charset'] = charset
    out = mtype
    for k in sorted(params):
        v = params[k]
        if not re.fullmatch(_TOKEN, v):
            v = '"' + re.sub(r'([\\"])', r'\\\1', v) + '"'
        out += '; ' + k + '=' + v
    return out


def etag_for(body):
    h = base64.b64encode(hashlib.sha1(body).digest()).decode('ascii')[:27]
    return 'W/"%x-%s"' % (len(body), h)


def http_date(t):
    return formatdate(t, usegmt=True)


class Response(object):
    def __init__(self, req):
        self.req = req
        self.status = 200
        self.headers = []          # [name, value], insertion order
        self.body = b''
        self.site = None
        self.owner = None

    # header helpers (case-insensitive, replace in place like Node)
    def get(self, name):
        n = name.lower()
        for h in self.headers:
            if h[0].lower() == n:
                return h[1]
        return None

    def set(self, name, value):
        n = name.lower()
        if n == 'content-type' and 'charset' not in value.lower():
            if re.match(r'text/|application/(?:javascript|json)',
                        value.split(';')[0].strip().lower()):
                value += '; charset=utf-8'
        for h in self.headers:
            if h[0].lower() == n:
                h[1] = value
                return self
        self.headers.append([name, value])
        return self

    def remove(self, name):
        n = name.lower()
        self.headers = [h for h in self.headers if h[0].lower() != n]

    # res.send(string | bytes | None)
    def send(self, chunk=None):
        if isinstance(chunk, str):
            ct = self.get('Content-Type')
            if ct is None:
                self.set('Content-Type', 'text/html')
            self.set('Content-Type', set_charset(self.get('Content-Type')))
            chunk = utf8(chunk)
        elif isinstance(chunk, bytes):
            if self.get('Content-Type') is None:
                self.set('Content-Type', 'application/octet-stream')
        if chunk is not None:
            self.set('Content-Length', str(len(chunk)))
            if self.get('ETag') is None:
                self.set('ETag', etag_for(chunk))
        if self.is_fresh():
            self.status = 304
        if self.status in (204, 304):
            for h in ('Content-Type', 'Content-Length', 'Transfer-Encoding'):
                self.remove(h)
            chunk = b''
        if chunk is None:
            self.set('Content-Length', '0')
            chunk = b''
        self.body = chunk
        return self

    def is_fresh(self):
        if self.req.method not in ('GET', 'HEAD'):
            return False
        if not (200 <= self.status < 300 or self.status == 304):
            return False
        return fresh(self.req.headers, self.get('ETag'), self.get('Last-Modified'))

    def json(self, obj):
        body = jsrt.json_stringify(obj) if obj is not jsrt.UNDEF else None
        if self.get('Content-Type') is None:
            self.set('Content-Type', 'application/json')
        return self.send(body)

    def jsonp(self, obj):
        body = jsrt.json_stringify(obj)
        callback = self.req.query.get('callback')
        if self.get('Content-Type') is None:
            self.set('X-Content-Type-Options', 'nosniff')
            self.set('Content-Type', 'application/json')
        if callback:
            self.set('X-Content-Type-Options', 'nosniff')
            self.set('Content-Type', 'text/javascript')
            callback = re.sub(r'[^\[\]\w$.]', '', callback, flags=re.ASCII)
            body = body.replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
            body = ('/**/ typeof ' + callback + " === 'function' && " +
                    callback + '(' + body + ');')
        return self.send(body)

    def redirect(self, status, address):
        address = encode_url(address)
        accept = self.req.get('accept')
        kind = negotiate(accept, ['text/plain', 'text/html'])
        text = STATUS_TEXT[status] + '. Redirecting to ' + address
        self.set('Location', address)
        vary = self.get('Vary')
        self.set('Vary', 'Accept' if not vary else vary + ', Accept')
        if kind == 'text/plain':
            body = text
            self.set('Content-Type', 'text/plain')
        elif kind == 'text/html':
            u = escape_attr(address)
            body = ('<p>' + STATUS_TEXT[status] + '. Redirecting to <a href="' +
                    u + '">' + u + '</a></p>')
            self.set('Content-Type', 'text/html')
        else:
            body = ''
        self.status = status
        # Express ends a redirect itself: no ETag, and the body is dropped
        # for HEAD.
        b = utf8(body)
        ct = self.get('Content-Type')
        if ct:
            self.set('Content-Type', set_charset(ct))
        self.set('Content-Length', str(len(b)))
        self.body = b'' if self.req.method == 'HEAD' else b
        return self


def escape_attr(s):
    return (s.replace('&', '&amp;').replace('"', '&quot;')
             .replace("'", '&#39;').replace('<', '&lt;').replace('>', '&gt;'))


_ENC_OK = re.compile(r"[A-Za-z0-9\-_.!~*'();/?:@&=+$,#\[\]%]")


def encode_url(url):
    """encodeurl: percent-encode what is not allowed in a URL, keeping
    existing escapes."""
    out = []
    for ch in url:
        if _ENC_OK.match(ch):
            out.append(ch)
        else:
            out.append(''.join('%%%02X' % b for b in utf8(ch)))
    return ''.join(out)


def negotiate(accept, available):
    """Pick the best of `available` for an Accept header (first wins ties)."""
    if not accept:
        return available[0]
    prefs = []
    for i, part in enumerate(accept.split(',')):
        bits = part.strip().split(';')
        t = bits[0].strip().lower()
        if not t:
            continue
        q = 1.0
        for b in bits[1:]:
            k, _, v = b.partition('=')
            if k.strip() == 'q':
                try:
                    q = float(v)
                except ValueError:
                    q = 0.0
        prefs.append((t, q, i))
    best = None
    for idx, a in enumerate(available):
        score = None
        for t, q, i in prefs:
            spec = 0
            if t == a:
                spec = 3
            elif t == a.split('/')[0] + '/*':
                spec = 2
            elif t in ('*/*', '*'):
                spec = 1
            if spec and (score is None or spec > score[1]):
                score = (q, spec, -i)
        if score is None or score[0] <= 0:
            continue
        key = (score[0], -idx)
        if best is None or key > best[0]:
            best = (key, a)
    return best[1] if best else None


def parse_http_date(s):
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(s).timestamp()
    except (TypeError, ValueError):
        return None


def fresh(req_headers, etag, last_modified):
    """The `fresh` module."""
    inm = req_headers.get('if-none-match')
    ims = req_headers.get('if-modified-since')
    if not inm and not ims:
        return False
    cc = req_headers.get('cache-control')
    if cc and re.search(r'(?:^|,)\s*?no-cache\s*?(?:,|$)', cc):
        return False
    if inm and inm.strip() != '*':
        if not etag:
            return False
        match = False
        for tok in re.split(r'\s*,\s*', inm.strip()):
            if tok == etag or tok == 'W/' + etag or 'W/' + tok == etag:
                match = True
                break
        if not match:
            return False
    if ims:
        if not last_modified:
            return False
        lm = parse_http_date(last_modified)
        sm = parse_http_date(ims)
        if lm is None or sm is None or lm > sm:
            return False
    return True
