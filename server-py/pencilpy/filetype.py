"""Port of content/src/filetype.js (mimeForFilename, effectiveMeta,
isDefaultMeta, wrapTurtle).  The browser editor shares the JavaScript
original, so wrapTurtle must stay byte-for-byte identical."""
import re

from .jsrt import (UNDEF, JSError, js_key_order, js_str, js_trim, json_parse,
                   json_stringify, jsre, truthy, JS_WS_CHARS)

MIME_BY_EXT = {
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'gif': 'image/gif',
    'png': 'image/png',
    'svg': 'image/svg+xml',
    'bmp': 'image/x-ms-bmp',
    'ico': 'image/x-icon',
    'py': 'text/x-python',
    'htm': 'text/html',
    'html': 'text/html',
    'csv': 'text/csv',
    'txt': 'text/plain',
    'text': 'text/plain',
    'css': 'text/css',
    'coffee': 'text/coffeescript',
    'js': 'text/javascript',
    'xml': 'text/xml',
    'json': 'text/json',
}


def mime_for_filename(filename):
    result = None
    if truthy(filename):
        filename = js_str(filename)
        if filename.find('.') > 0:
            ext = filename[filename.rfind('.') + 1:]
            result = MIME_BY_EXT.get(ext)
    if not result:
        result = 'text/x-pencilcode'
    if result.startswith('text/'):
        result += ';charset=utf-8'
    return result


def infer_script_type(filename):
    mime = mime_for_filename(filename)
    if mime.startswith('text/x-pencilcode'):
        mime = 'text/coffeescript'
    return re.sub(r';.*$', '', mime)


# ------------------------------------------------------------- scanHtmlTop

_R_COMMENT = jsre(r'^<!--[^-]*(?:-(?:[^-]|-[^>])[^-]*)*-*-->')
_R_TAG = jsre(r'^<([^\s>]+\b)\s*(?:[^\s=>]+\s*=\s*'
              r'''(?:[^\s>]+|'[^']*'|"[^"]")\s*)*\s*>''')
_R_HEADTAG = jsre(r'(?:!doctype|html|head|link|meta|base|title|script|style|'
                  r'\/\w+)', re.I)
_R_SPECIAL = re.compile(r'(?:title|style|script)\Z', re.I | re.ASCII)
_R_BODY = re.compile(r'body\Z', re.I | re.ASCII)


def scan_html_top(html):
    if not isinstance(html, str):
        raise JSError('sofar.replace is not a function', 'TypeError')
    sofar = html
    scanned = False
    result = {'pos': {}}
    hlen = len(html)
    while True:
        ln = len(sofar)
        sofar = sofar.lstrip(JS_WS_CHARS)
        if len(sofar) < ln:
            continue
        m = _R_COMMENT.match(sofar)
        if m:
            sofar = sofar[m.end():]
        if len(sofar) < ln:
            scanned = True
            continue
        match = _R_TAG.match(sofar)
        if match and _R_HEADTAG.fullmatch(match.group(1)):
            scanned = True
            key = match.group(1).lower()
            if key not in result['pos']:
                result['pos'][key] = {'index': hlen - len(sofar),
                                      'length': len(match.group(0))}
            sofar = sofar[len(match.group(0)):]
            if not _R_SPECIAL.match(match.group(1)):
                continue
            endpat = re.compile('</(' + match.group(1) + r'\b)[^>]*>',
                                re.I | re.ASCII)
            m2 = endpat.search(sofar)
            if m2:
                key2 = m2.group(1).lower()
                if key2 not in result['pos']:
                    result['pos'][key2] = {'index': hlen - len(sofar),
                                           'length': len(m2.group(0))}
                sofar = sofar[m2.start() + len(m2.group(0)):]
            continue
        if match and _R_BODY.match(match.group(1)):
            scanned = True
            result['hasbody'] = True
        result['bodypos'] = (hlen - len(sofar)) if scanned else 0
        return result


# ------------------------------------------------------------ effectiveMeta

_DEFAULT_LIBS = [{'name': 'turtle', 'src': '//{site}/turtlebits.js'}]
_DEFAULT_JSON = ('{"type":"text/coffeescript","libs":'
                 '[{"name":"turtle","src":"//{site}/turtlebits.js"}]}')


def _is_object(v):
    return isinstance(v, (dict, list))


def effective_meta(inp):
    """effectiveMeta(input): input is a doc {data, meta[, mime]} or a meta."""
    doc = None
    meta = inp
    if truthy(inp) and isinstance(inp, dict) and 'meta' in inp:
        doc = inp
        meta = inp['meta']
    if (isinstance(meta, dict) and truthy(meta.get('type')) and
            truthy(meta.get('lib'))):
        return meta
    if truthy(meta) and _is_object(meta):
        meta = json_parse(json_stringify(meta))
    else:
        meta = {}
    if isinstance(meta, list):
        meta = {}      # properties on an array never show up in JSON
    if not truthy(meta.get('type')):
        meta['type'] = 'text/coffeescript'
        if doc is not None and truthy(doc.get('mime')):
            if str(doc['mime']).startswith('text/x-python'):
                meta['type'] = 'text/x-python'
                meta['libs'] = [
                    {'name': 'turtle', 'src': '//{site}/turtlebits.js'},
                    {'name': 'skulpt.min', 'src': '//{site}/lib/skulpt.min.js'},
                    {'name': 'skulpt-stdlib',
                     'src': '//{site}/lib/skulpt-stdlib.js'},
                    {'name': 'python-script',
                     'src': '//{site}/lib/python-script.js'}]
    if not truthy(meta.get('libs')):
        meta['libs'] = [dict(x) for x in _DEFAULT_LIBS]
    return meta


def is_default_meta(meta):
    if meta is None:
        return True
    if isinstance(meta, list):
        return False
    return json_stringify(effective_meta(meta)) == _DEFAULT_JSON


# ---------------------------------------------------------------- wrapTurtle

def escape_html(s):
    s = js_str(s)
    return (s.replace('"', '&quot;').replace('<', '&lt;')
             .replace('>', '&gt;').replace('&', '&amp;'))


def _get(obj, name):
    """obj.name with JavaScript failure behavior for null."""
    if obj is None:
        raise JSError("Cannot read property '%s' of null" % name, 'TypeError')
    if isinstance(obj, dict):
        return obj.get(name)
    return None


def wrap_turtle(doc, domain):
    meta = effective_meta(doc)
    html = meta.get('html')
    html = html if truthy(html) else ''
    topinfo = scan_html_top(html)
    pos = topinfo['pos']
    prefix = []
    suffix = []
    if pos.get('!doctype') is None:
        prefix.append('<!doctype html>')
        if pos.get('html') is None:
            prefix.append('<html>')
            suffix.insert(0, '</html>')
    bodypos = topinfo.get('bodypos')
    if truthy(meta.get('css')):
        headneeded = (bodypos == 0)
        if headneeded:
            prefix.append('<head>')
        else:
            splithead = bodypos
            newline = 0
            if pos.get('/head'):
                splithead = min(splithead, pos['/head']['index'])
            if splithead > 0:
                if html[splithead:splithead + 1] == '\n':
                    newline = 1
                prefix.append(html[0:splithead - newline])
                html = html[splithead:]
        prefix.extend(['<style>', js_str(meta['css']), '</style>'])
        if headneeded:
            prefix.append('</head>')
            if not topinfo.get('hasbody'):
                prefix.append('<body>')
                suffix.insert(0, '</body>')
    elif bodypos == 0 and not topinfo.get('hasbody'):
        prefix.append('<body>')
        suffix.insert(0, '</body>')
    elif js_trim(html[bodypos:]) == '':
        suffix.insert(0, '<body></body>')

    scripts = []
    text = doc['data']
    libs = meta['libs']
    if isinstance(libs, list):
        lib_items = libs
    elif isinstance(libs, str):
        lib_items = [None] * len(libs)   # chars have no .src
    else:
        lib_items = []
    for lib in lib_items:
        if lib is None and isinstance(libs, list):
            raise JSError("Cannot read property 'src' of null", 'TypeError')
        src = lib['src'] if isinstance(lib, dict) and 'src' in lib else UNDEF
        attrs_dict = lib.get('attrs') if isinstance(lib, dict) else None
        attrs = ''
        if truthy(attrs_dict):
            if isinstance(attrs_dict, dict):
                for att in js_key_order(list(attrs_dict.keys())):
                    attrs += (' ' + att + '="' +
                              escape_html(attrs_dict[att]) + '"')
            elif isinstance(attrs_dict, list):
                for i, v in enumerate(attrs_dict):
                    attrs += ' ' + str(i) + '="' + escape_html(v) + '"'
        srcs = js_str(src)
        if '{site}' in srcs:
            srcs = srcs.replace('{site}', domain)
            scripts.append('<script src="' + srcs + '" crossorigin="anonymous"'
                           ' type="' + infer_script_type(srcs) + '"' +
                           attrs + '></script>')
        else:
            scripts.append('<script src="' + srcs + '"' +
                           ' type="' + infer_script_type(src) + '"' +
                           attrs + '></script>')

    maintype = None
    seeline = '\n\n'
    if meta.get('type') == 'text/x-python':
        maintype = 'text/x-python'
        seeline = '# Initialization / clearing goes here\n\n'
    else:
        maintype = 'text/coffeescript'
        dm = doc.get('meta')
        if truthy(dm) and isinstance(dm, dict) and truthy(dm.get('type')):
            maintype = dm['type']
        mt = js_str(maintype)
        if re.search('javascript', mt, re.I | re.ASCII):
            seeline = 'eval(this._start_ide_js_);\n\n'
        elif 'coffeescript' in mt:
            seeline = 'eval(this._start_ide_cs_);\n\n'
    mainscript = seeline + text
    mainscript = ('<script type="' + js_str(maintype) + '">\n' + mainscript +
                  '\n</script>')
    return ('\n'.join(prefix) + html + ''.join(scripts) + mainscript +
            ''.join(suffix))
