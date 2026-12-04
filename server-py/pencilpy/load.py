"""Port of server/load.js: GET /load, /code, /home, /run, /print."""
import math
import os
import re
import threading

from . import filemeta, filetype, jsrt
from .dirloader import DirLoader
from .jsrt import (ImmediateReturn, JSError, error_exit, js_str, js_trim,
                   JS_WS_CHARS, truthy)
from .save import Utils, filename_from_uri

MAX_DIR_ENTRIES = 600
MAX_DIR_CACHE_AGE = 30 * 60 * 1000       # never serve older cached listings
AUTO_REBUILD_CACHE_AGE = 2 * 60 * 1000   # rebuild in the background past this
SHARE_SITE = ('share', 'gymstage')


def read_file(path):
    """fs.readFileSync with Node-style error messages."""
    try:
        with open(path, 'rb') as f:
            return f.read()
    except FileNotFoundError:
        raise JSError("ENOENT: no such file or directory, open '%s'" % path)
    except IsADirectoryError:
        raise JSError('EISDIR: illegal operation on a directory, read')
    except PermissionError:
        raise JSError("EACCES: permission denied, open '%s'" % path)


def escape_html(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def add_indent_guides(line):
    m = re.match(r'(?:  )*', line)
    leading = len(m.group(0))
    return line[:leading].replace('  ', '<s>  </s>') + line[leading:]


def add_html_line_numbers(data):
    lines = data.rstrip(JS_WS_CHARS).split('\n')
    spaces = max(3, len(str(len(lines))))
    out = []
    for j, text in enumerate(lines):
        line = str(j + 1)
        while len(line) < spaces:
            line = ' ' + line
        out.append(line + '<s>  </s>' + add_indent_guides(escape_html(text)))
    return '\n'.join(out)


class Loader(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.u = Utils(cfg)
        self.dir_caches = {}
        self.lock = threading.Lock()

    def get_dir_cache(self, d):
        with self.lock:
            c = self.dir_caches.get(d)
            if c is None:
                c = self.dir_caches[d] = DirLoader(d)
            return c

    def user_has_key(self, user):
        if not user:
            return False
        keydir = self.u.key_dir(user)
        if not self.u.is_present(keydir, 'dir'):
            return False
        return len(os.listdir(keydir)) > 0

    def is_valid_new_file(self, absfile):
        d = jsrt.dirname(absfile)
        while True:
            if not d.startswith(self.cfg.datadir):
                return False
            try:
                if os.path.isdir(d):
                    return True
            except OSError:
                pass
            nd = jsrt.dirname(d)
            if nd == d:
                return False
            d = nd

    # ------------------------------------------------------------ handler

    def handle_load(self, req, res, fmt):
        filename = filename_from_uri(req) or ''
        state = {'filename': filename}      # the name as rewritten so far
        try:
            self._load(req, res, fmt, filename, state)
        except (ImmediateReturn, JSError) as e:
            self._load_error(res, fmt, e, state['filename'])
        except OSError as e:
            self._load_error(res, fmt, JSError('%s: %s' % (e.__class__.__name__, e)),
                             state['filename'])

    def _load_error(self, res, fmt, e, filename):
        if fmt == 'json':
            obj = e.jsonObj if truthy(e.jsonObj) else {'error': e.to_string()}
            res.jsonp(obj)
        else:
            res.set('Content-Type', 'text/html')
            if 'ENOENT' in e.message:
                res.status = 404
                res.send('<html><body><plaintext>' + '404: ' +
                         filename.replace('/', ': ', 1) + ' not found.')
            else:
                res.send('<html><body><plaintext>' + e.message)

    def _load(self, req, res, fmt, filename, state):
        u = self.u
        cfg = self.cfg
        origfilename = filename
        prefix = req.param('prefix', '')
        rawcount = req.param('count')
        if rawcount is None:
            count = float(MAX_DIR_ENTRIES)
        else:
            count = jsrt.js_to_number(rawcount)
            if not math.isnan(count):
                count = min(count, float(MAX_DIR_ENTRIES))
        user = res.owner or ''

        is_root_listing = (not user) and filename == '' and fmt == 'json'
        is_share_site = user in SHARE_SITE and filename == '' and fmt == 'json'

        if user:
            u.validate_user_name(user)
            if len(filename) > 0:
                filename = jsrt.join(user, filename)
            else:
                filename = user + '/'
        state['filename'] = filename

        if len(filename) > 0:
            if not u.is_file_name_valid(filename, False):
                error_exit('Bad filename: ' + filename)

        absfile = u.make_absolute(filename)

        if fmt == 'json':
            haskey = self.user_has_key(user)

            if u.is_present(absfile, 'file'):
                data, meta = filemeta.parse_meta_string(read_file(absfile))
                st = os.stat(absfile)
                res.set('Cache-Control', 'must-revalidate')
                resp = {'file': '/' + filename, 'data': data, 'auth': haskey,
                        'mtime': st.st_mtime_ns // 1000000,
                        'mime': filetype.mime_for_filename(filename)}
                if meta is not None:
                    resp['meta'] = meta
                res.jsonp(resp)
                return

            if u.is_present(absfile, 'dir'):
                if len(filename) > 0 and filename[-1] != '/':
                    filename += '/'
                if is_root_listing or is_share_site:
                    self._send_cached(res, absfile, user, prefix, count)
                    return
                loader = DirLoader(absfile)
                loader.rebuild()
                res.set('Cache-Control', 'must-revalidate')
                res.jsonp({'directory': '/' + filename,
                           'list': loader.read_prefix(prefix, count),
                           'auth': haskey})
                return

            if (len(filename) > 0 and filename[-1] != '/' and
                    self.is_valid_new_file(absfile)):
                res.set('Cache-Control', 'must-revalidate')
                res.jsonp({'error': 'could not read file ' + filename,
                           'data': '', 'newfile': True,
                           'file': '/' + filename, 'auth': haskey,
                           'info': absfile})
                return

            error_exit('Could not read file ' + filename)

        elif fmt == 'code':
            mt = filetype.mime_for_filename(filename)
            data, meta = filemeta.parse_meta_string(read_file(absfile))
            res.set('Cache-Control', 'must-revalidate')
            if truthy(meta) and isinstance(meta, dict) and truthy(meta.get('type')):
                ctype = js_str(meta['type'])
            else:
                ctype = re.sub(r'\bx-pencilcode\b', 'cofeescript', mt, count=1,
                               flags=re.ASCII)
            res.set('Content-Type', ctype)
            res.send(data)
            return

        elif fmt == 'print':
            mt = filetype.mime_for_filename(filename)
            data, meta = filemeta.parse_meta_string(read_file(absfile))
            if not mt.startswith('text'):
                res.set('Content-Type', mt)
                res.send(data)
                return
            res.set('Cache-Control', 'must-revalidate')
            res.set('Content-Type', 'text/html;charset=utf-8')
            out = ['<!doctype html>', '<html>', '<head>',
                   '<title>' + filename.replace('/', ': ', 1) + '</title>',
                   '<style>',
                   'pre:nth-child(2) { padding-top: 100px; }',
                   's { border-right: 1px dotted skyblue; margin-right: -1; '
                   'text-decoration: none; }',
                   '</style>', '</head>', '<body>', '<pre>']
            needline = False
            rule = '<br><hr style="border:none;height:1px;background:black">'
            if js_trim(data):
                out.append(add_html_line_numbers(data))
                needline = True
            mm = meta if isinstance(meta, dict) else {}
            for field in ('css', 'html'):
                v = mm.get(field)
                if truthy(v) and js_trim(js_str(v)):
                    if needline:
                        out.append(rule)
                    out.append(add_html_line_numbers(js_str(v)))
                    needline = True
            out.extend(['</pre>', '</body>', '</html>'])
            res.send('\n'.join(out))
            return

        elif fmt == 'run':
            self._run(req, res, filename, origfilename, absfile)

    def _send_cached(self, res, absfile, user, prefix, count):
        dc = self.get_dir_cache(absfile)
        ok = True
        if prefix:
            dc.update(prefix)
        elif dc.age() > MAX_DIR_CACHE_AGE:
            with dc.lock:
                if dc.age() > MAX_DIR_CACHE_AGE:
                    ok = dc.rebuild()
        dirname = jsrt.join('/', user)
        if not ok:
            data = {'error': 'Could not read file ' + dirname}
        else:
            data = {'directory': dirname,
                    'list': dc.read_prefix(prefix, count),
                    'age': dc.age(),
                    'rebuildMs': dc.rebuild_ms,
                    'auth': False}
            if dc.age() > AUTO_REBUILD_CACHE_AGE:
                t = threading.Thread(target=dc.rebuild)
                t.daemon = True
                t.start()
        res.set('Cache-Control', 'must-revalidate')
        res.set('Content-Type', 'text/javascript')
        res.jsonp(data)

    def _run(self, req, res, filename, origfilename, absfile):
        u = self.u
        reqpath = req.rel_path
        if u.is_present(absfile, 'file'):
            mt = filetype.mime_for_filename(filename)
            data, meta = filemeta.parse_meta_string(read_file(absfile))
            if mt.startswith('text/x-pencilcode'):
                data = filetype.wrap_turtle({'data': data, 'meta': meta},
                                            res.site)
                mt = mt.replace('x-pencilcode', 'html', 1)
            res.set('Cache-Control', 'must-revalidate')
            res.set('Content-Type', mt)
            res.send(data)
            return
        elif u.is_present(absfile, 'dir'):
            if len(filename) > 0 and filename[-1] != '/':
                res.redirect(301, '/home' + reqpath + '/')
                return
            res.set('Cache-Control', 'must-revalidate')
            res.set('Content-Type', 'text/html;charset=utf-8')
            text = '<title>' + reqpath + '</title>'
            text += '<style>\n'
            text += 'body { font-family:Arial,sans-serif; }\n'
            text += 'pre {\n'
            text += '-moz-column-count:3;\n'
            text += '-webkit-column-count:3;\n'
            text += 'column-count:3;\n'
            text += '}\n'
            text += '</style>\n'
            text += '<h3>' + req.hostname + reqpath + '</h3>\n'
            text += '<pre>\n'
            last = reqpath.rfind('/')
            if last > 0:
                prev = reqpath[:last].rfind('/')
                if prev >= 0:
                    parent = reqpath[:prev + 1]
                    text += '<a href="/home' + parent
                    text += '" style="background:yellow">Up to ' + parent
                    text += '</a>\n'
            contents = sorted(os.listdir(absfile))
            for name in contents:
                if name[0] == '.':
                    continue
                af = jsrt.join(absfile, name)
                if u.is_present(af, 'dir') and name[-1] != '/':
                    name += '/'
                link = '<a href="/home' + reqpath + name + '">' + name + '</a>'
                if u.is_present(af, 'file'):
                    link += (' <a href="/edit' + reqpath + name +
                             '" style="color:lightgray" rel="nofollow">edit</a>')
                text += link + '\n'
            text += '</pre>\n'
            if len(contents) == 0:
                text += '(directory is empty)<br>\n'
            res.send(text)
            return
        elif filename[-1:] == '/':
            res.redirect(301, jsrt.dirname(filename[:-1]) + '/')
            return
        else:
            res.set('Cache-Control', 'must-revalidate')
            res.set('Content-Type', 'text/html;charset=utf-8')
            text = '<pre>\n'
            text += 'No file ' + origfilename + ' found.\n\n'
            strip = reqpath[:-1] if reqpath[-1:] == '/' else reqpath
            parent = jsrt.dirname(strip) + '/'
            text += '<a href="' + parent + '">Up to ' + parent + '</a>\n'
            ext_idx = filename.rfind('.')
            if ext_idx > 0:
                ext = filename[ext_idx + 1:]
                if ext in ('htm', 'html', 'js', 'css'):
                    text += ('<a href="/edit/' + origfilename +
                             '" rel="nofollow">Create /home/' + origfilename +
                             '</a>\n')
            text += '</pre>\n'
            res.send(text)
            return
