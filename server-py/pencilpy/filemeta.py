"""Port of server/filemeta.js: the @META trailer format.

A program is held as a JavaScript string.  On disk the text is written as
latin1 bytes unless it has a character above 0xFF (then utf8) or meta.encoding
says otherwise; the META JSON trailer is always utf8."""
import base64
import binascii
import re

from .jsrt import JSError, js_trim, json_parse, json_stringify, truthy, utf8


def _esc_cs(s):
    return s.replace('###', '##\\u0023')


def _esc_js(s):
    return s.replace('*/', '*\\/')


def _esc_py(s):
    return s.replace("'''", "''\\'")


def _esc_html(s):
    return s.replace('-->', '--\\u003E')


DELIMITERS = [
    {'type': None, 'start': '###@META\n', 'end': '\nMETA@###', 'escape': _esc_cs},
    {'type': re.compile(r'\bjava(?:script)?\b', re.I | re.A),
     'start': '/**@META\n', 'end': '\nMETA@**/', 'escape': _esc_js},
    {'type': re.compile(r'\bpython\b', re.I | re.A),
     'start': "'''@META\n", 'end': "\nMETA@'''", 'escape': _esc_py},
    {'type': re.compile(r'\bhtml\b', re.I | re.A),
     'start': '<!--@META\n', 'end': '\nMETA@-->', 'escape': _esc_html},
]

_ENCODINGS = {
    'utf8': 'utf8', 'utf-8': 'utf8', 'hex': 'hex', 'ascii': 'ascii',
    'latin1': 'latin1', 'binary': 'latin1', 'base64': 'base64',
    'ucs2': 'utf16le', 'ucs-2': 'utf16le', 'utf16le': 'utf16le',
    'utf-16le': 'utf16le',
}


def _encoding_name(enc):
    """Buffer.isEncoding(enc): the canonical name, or None."""
    if not isinstance(enc, str):
        return None
    return _ENCODINGS.get(enc.lower())


def _decode(buf, enc):
    if enc == 'utf8':
        return buf.decode('utf-8', 'replace')
    if enc == 'latin1':
        return buf.decode('latin1')
    if enc == 'ascii':
        return bytes(b & 0x7f for b in buf).decode('latin1')
    if enc == 'utf16le':
        return buf[:len(buf) // 2 * 2].decode('utf-16-le', 'replace')
    if enc == 'hex':
        return buf.hex()
    return base64.b64encode(buf).decode('ascii')


def _encode(s, enc):
    if enc == 'utf8':
        return utf8(s)
    units = s.encode('utf-16-le', 'surrogatepass')
    if enc in ('latin1', 'ascii'):
        return units[0::2]            # low byte of each UTF-16 code unit
    if enc == 'utf16le':
        return units
    if enc == 'hex':
        if len(s) % 2:
            raise JSError('Invalid hex string', 'TypeError')
        out = bytearray()
        for i in range(0, len(s) - 1, 2):
            try:
                out.append(int(s[i:i + 2], 16))
            except ValueError:
                break
        return bytes(out)
    try:
        t = re.sub(r'[^A-Za-z0-9+/\-_]', '', s).replace('-', '+').replace('_', '/')
        return base64.b64decode(t + '=' * (-len(t) % 4))
    except (binascii.Error, ValueError):
        return b''


def parse_meta_string(buf):
    """parseMetaString(buf) -> (data, meta); meta is None when absent."""
    string = buf.decode('latin1')
    for d in DELIMITERS:
        end = string.rfind(d['end'])
        if end < 0:
            continue
        limit = string.rfind(d['start'])
        if limit < 0:
            continue
        start = limit + len(d['start'])
        if start >= end:
            continue
        if js_trim(string[end + len(d['end']):]):
            continue
        try:
            meta = json_parse(buf[start:end].decode('utf-8', 'replace'))
            enc = None
            if isinstance(meta, dict) and truthy(meta.get('encoding')):
                enc = _encoding_name(meta['encoding'])
            return _decode(buf[0:limit], enc or 'latin1'), meta
        except (ValueError, RecursionError):
            pass
    return string, None


def print_meta_string(data, meta, mimetype):
    """printMetaString(data, meta, type) -> bytes to store."""
    latin1_ok = all(ord(c) <= 0xFF for c in data)
    if (meta is None and
            (data.rfind('META@') == -1 or data.rfind('@META') == -1) and
            latin1_ok):
        return data.encode('latin1')
    d = DELIMITERS[0]
    typ = mimetype
    if truthy(meta) and isinstance(meta, dict) and truthy(meta.get('type')):
        typ = meta['type']
    if truthy(typ):
        t = typ if isinstance(typ, str) else str(typ)
        for cand in DELIMITERS[1:]:
            if cand['type'].search(t):
                d = cand
                break
    enc = 'latin1'
    name = None
    if isinstance(meta, dict) and truthy(meta.get('encoding')):
        name = _encoding_name(meta['encoding'])
    if name:
        enc = name
    elif not latin1_ok:
        if not truthy(meta):
            meta = {}
        if isinstance(meta, dict):
            meta['encoding'] = 'utf8'
        enc = 'utf8'
    trailer = d['start'] + d['escape'](json_stringify(meta)) + d['end']
    return _encode(data, enc) + trailer.encode('utf-8')
