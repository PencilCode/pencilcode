"""Helpers that reproduce the JavaScript / Node 6 semantics the Pencil Code
backend depends on (whitespace, regex classes, JSON, numbers, path module)."""
import json
import math
import re
from decimal import Decimal

# JavaScript's whitespace set (String.prototype.trim and the regex \s).
JS_WS_CHARS = ('\t\n\x0b\x0c\r \xa0 ' +
               ''.join(chr(c) for c in range(0x2000, 0x200b)) +
               '    　﻿')
_WS_INNER = ('\\t\\n\\x0b\\x0c\\r \\xa0\\u1680\\u2000-\\u200a'
             '\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff')


def js_trim(s):
    return s.strip(JS_WS_CHARS)


def jsre(pattern, flags=0):
    """Compile a JS-syntax pattern: \\s and \\S use the JS whitespace set;
    \\w, \\b, \\d are ASCII; the i flag is ASCII-only."""
    out = []
    i = 0
    in_class = False
    while i < len(pattern):
        c = pattern[i]
        if c == '\\' and i + 1 < len(pattern):
            n = pattern[i + 1]
            if n == 's':
                out.append(_WS_INNER if in_class else '[' + _WS_INNER + ']')
            elif n == 'S':
                if in_class:
                    raise ValueError('\\S in class unsupported')
                out.append('[^' + _WS_INNER + ']')
            else:
                out.append(c + n)
            i += 2
            continue
        if c == '[' and not in_class:
            in_class = True
        elif c == ']' and in_class:
            in_class = False
        out.append(c)
        i += 1
    return re.compile(''.join(out), flags | re.ASCII)


class JSError(Exception):
    """A non-deliberate JavaScript Error (TypeError etc.).  `message` is what
    Node would print."""
    def __init__(self, message, name='Error'):
        Exception.__init__(self, message)
        self.message = message
        self.name = name
        self.jsonObj = None

    def to_string(self):
        return self.name + ': ' + self.message


class ImmediateReturn(Exception):
    def __init__(self, message, jsonObj):
        Exception.__init__(self, message)
        self.message = message
        self.jsonObj = jsonObj

    def to_string(self):
        return 'Error: ' + self.message


def error_exit(msg):
    raise ImmediateReturn(msg, {'error': msg})


# ---------------------------------------------------------------- numbers

_DEC = re.compile(r'[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)',
                  re.ASCII)


def js_to_number(s):
    """Number(string)."""
    t = js_trim(s)
    if t == '':
        return 0.0
    m = re.fullmatch(r'([+-]?)Infinity', t)
    if m:
        return -math.inf if m.group(1) == '-' else math.inf
    m = re.fullmatch(r'0[xX]([0-9a-fA-F]+)', t)
    if m:
        return float(int(m.group(1), 16))
    m = re.fullmatch(r'0[bB]([01]+)', t)
    if m:
        return float(int(m.group(1), 2))
    m = re.fullmatch(r'0[oO]([0-7]+)', t)
    if m:
        return float(int(m.group(1), 8))
    if _DEC.fullmatch(t):
        return float(t)
    return math.nan


def js_num_str(x):
    """Number::toString for a finite number."""
    if isinstance(x, int) and not isinstance(x, bool):
        if abs(x) < 2 ** 53:
            return str(x)
        x = float(x)
    if x == 0:
        return '0'
    sign = '-' if x < 0 else ''
    d = Decimal(repr(abs(x)))
    _, digits, exp = d.as_tuple()
    ds = ''.join(map(str, digits)).rstrip('0') or '0'
    n = len(digits) + exp          # value = 0.<digits> * 10**n
    k = len(ds)
    if k <= n <= 21:
        return sign + ds + '0' * (n - k)
    if 0 < n <= 21:
        return sign + ds[:n] + '.' + ds[n:]
    if -6 < n <= 0:
        return sign + '0.' + '0' * (-n) + ds
    e = n - 1
    es = ('+' if e >= 0 else '-') + str(abs(e))
    if k == 1:
        return sign + ds + 'e' + es
    return sign + ds[0] + '.' + ds[1:] + 'e' + es


def _norm_num(f):
    if math.isfinite(f) and f == math.floor(f) and abs(f) < 2 ** 53:
        return int(f)
    return f


# ------------------------------------------------------------------- JSON

def _bad_const(name):
    raise ValueError('bad constant ' + name)


def json_parse(text):
    """JSON.parse (raises ValueError on syntax errors)."""
    return json.loads(text,
                      parse_float=lambda s: _norm_num(float(s)),
                      parse_int=lambda s: _norm_num(float(s)),
                      parse_constant=_bad_const)


_ESC = {'"': '\\"', '\\': '\\\\', '\b': '\\b', '\f': '\\f',
        '\n': '\\n', '\r': '\\r', '\t': '\\t'}
_ESC_RE = re.compile(r'["\\\x00-\x1f]')
_INDEX_RE = re.compile(r'(?:0|[1-9][0-9]{0,9})\Z')


def _esc(m):
    c = m.group(0)
    return _ESC.get(c) or '\\u%04x' % ord(c)


def json_quote(s):
    return '"' + _ESC_RE.sub(_esc, s) + '"'


def js_key_order(keys):
    """Own property order of a JS object: array-index keys ascending, then
    the rest in insertion order."""
    idx = [k for k in keys if _INDEX_RE.match(k) and int(k) < 4294967295]
    if not idx:
        return list(keys)
    idx.sort(key=int)
    s = set(idx)
    return idx + [k for k in keys if k not in s]


class _Undef(object):
    def __repr__(self):
        return 'UNDEF'


UNDEF = _Undef()


def json_stringify(v):
    """JSON.stringify(v), compact."""
    if v is None:
        return 'null'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, str):
        return json_quote(v)
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            return 'null'
        return js_num_str(_norm_num(v) if isinstance(v, float) else v)
    if isinstance(v, list):
        return '[' + ','.join('null' if x is UNDEF else json_stringify(x)
                              for x in v) + ']'
    if isinstance(v, dict):
        parts = []
        for k in js_key_order(list(v.keys())):
            val = v[k]
            if val is UNDEF:
                continue
            parts.append(json_quote(k) + ':' + json_stringify(val))
        return '{' + ','.join(parts) + '}'
    raise TypeError('cannot stringify %r' % (v,))


_LONE = re.compile('[\ud800-\udfff]')


def utf8(s):
    """Encode like Node: lone surrogates become U+FFFD."""
    try:
        return s.encode('utf-8')
    except UnicodeEncodeError:
        return _LONE.sub('�', s).encode('utf-8')


def utf16_len(s):
    return len(s) + sum(1 for c in s if ord(c) > 0xFFFF)


def js_str(v):
    """String(v) for the value kinds that can appear in parsed meta."""
    if v is None:
        return 'null'
    if v is UNDEF:
        return 'undefined'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        if isinstance(v, float) and math.isnan(v):
            return 'NaN'
        return js_num_str(v)
    if isinstance(v, list):
        return ','.join('' if x is None else js_str(x) for x in v)
    return '[object Object]'


def truthy(v):
    if v is None or v is UNDEF or v is False:
        return False
    if isinstance(v, str):
        return v != ''
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return not (v == 0 or (isinstance(v, float) and math.isnan(v)))
    return True


# ------------------------------------------------------------ node path

def normalize(p):
    if p == '':
        return '.'
    isabs = p[0] == '/'
    trailing = p[-1] == '/'
    segs = []
    for seg in p.split('/'):
        if seg in ('', '.'):
            continue
        if seg == '..':
            if segs and segs[-1] != '..':
                segs.pop()
            elif not isabs:
                segs.append('..')
        else:
            segs.append(seg)
    path = '/'.join(segs)
    if not path and not isabs:
        path = '.'
    if path and trailing:
        path += '/'
    if isabs:
        path = '/' + path
    return path


def join(*parts):
    parts = [p for p in parts if p != '']
    if not parts:
        return '.'
    return normalize('/'.join(parts))


def dirname(p):
    if p == '':
        return '.'
    hasroot = p[0] == '/'
    q = p.rstrip('/')
    if q == '':
        return '/'
    i = q.rfind('/')
    if i == -1:
        return '/' if hasroot else '.'
    d = q[:i].rstrip('/')
    if d == '':
        return '/'
    return d


def basename(p):
    q = p.rstrip('/')
    return q[q.rfind('/') + 1:]


def resolve(p):
    """path.resolve for an absolute p: normalize and drop a trailing slash."""
    n = normalize(p)
    if len(n) > 1 and n.endswith('/'):
        n = n[:-1]
    return n
