"""Routing: the equivalent of server/serverbase.js (+ Express mounting)."""
import os
import re

from . import jsrt
from .httpx import Request, Response
from .load import Loader
from .save import Saver
from .static import serve_static

MAX_BODY = 10 * 1024 * 1024

_STATIC_EXT = re.compile(r'\.(?:png|gif|jpg|jpeg|ico|bmp|pdf)\Z')
_SITE_RE = re.compile(r'(?:(.*)\.)?([^.]*.{8})\Z')
_MOUNTS = ('load', 'save', 'code', 'home', 'run', 'print', 'thumb', 'log',
           'img')


class Config(object):
    def __init__(self, datadir, cachedir):
        self.datadir = jsrt.resolve(os.path.abspath(datadir))
        self.cachedir = jsrt.resolve(os.path.abspath(cachedir))


def split_site_owner(hostname):
    """site = hostname.replace(/(?:(.*)\\.)?([^.]*.{8})$/, '$2');
    owner = hostname.substring(0, hostname.length - site.length - 1)."""
    m = _SITE_RE.search(hostname)
    site = hostname[:m.start()] + m.group(2) if m else hostname
    n = len(hostname) - len(site) - 1
    return site, hostname[:max(0, n)]


class App(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.saver = Saver(cfg)
        self.loader = Loader(cfg)

    def handle(self, req):
        res = Response(req)
        host = req.hostname
        if host is None:
            return self._error_page(res, 500, 'Internal Server Error')
        res.site, res.owner = split_site_owner(host)
        res.set('Access-Control-Allow-Origin', '*')
        res.set('X-XSS-Protection', '0')

        mount, rest = self._match_mount(req.path)
        if mount is not None:
            req.rel_path = rest if rest.startswith('/') else '/' + rest
            if (mount in ('save', 'load', 'code', 'home', 'run', 'print') and
                    self._too_big(req)):
                return self._error_page(res, 413, 'Payload Too Large')
            self._dispatch(mount, req, res)
            return res
        return self._not_found(req, res, req.url)

    # ----------------------------------------------------------- routing

    @staticmethod
    def _match_mount(path):
        low = path.lower()
        for m in _MOUNTS:
            p = '/' + m
            if low == p or low.startswith(p + '/'):
                return m, path[len(p):] or '/'
        return None, None

    @staticmethod
    def _too_big(req):
        try:
            n = int(req.get('content-length') or 0)
        except ValueError:
            n = 0
        ctype = (req.get('content-type') or '').split(';')[0].strip().lower()
        return ctype == 'application/x-www-form-urlencoded' and n > MAX_BODY

    def _dispatch(self, mount, req, res):
        rel_url = req.rel_path + ('?' + req.query_string if req.query_string else '')
        if mount == 'load':
            self.loader.handle_load(req, res, 'json')
        elif mount == 'save':
            self.saver.handle_save(req, res)
        elif mount in ('code', 'home', 'run', 'print'):
            style = {'code': 'code', 'home': 'run', 'run': 'run',
                     'print': 'print'}[mount]
            if not _STATIC_EXT.search(rel_url):
                self.loader.handle_load(req, res, style)
            else:
                self._static_user_data(req, res, mount, rel_url)
        elif mount == 'thumb':
            self._thumb(req, res, rel_url)
        elif mount == 'img':
            from .img import handle_img
            handle_img(req, res, self.cfg)
        elif mount == 'log':
            res.status = 204
            res.send(None)

    def _static_user_data(self, req, res, mount, rel_url):
        user = res.owner
        urlpath = '/' + user + '/' + req.rel_path.lstrip('/')
        if not serve_static(req, res, self.cfg.datadir, urlpath):
            self._reset(res)
            self._not_found(req, res, '/' + mount + urlpath +
                            ('?' + req.query_string if req.query_string else ''))

    def _thumb(self, req, res, rel_url):
        from .dirloader import make_thumb_path
        user = res.owner
        pathname = req.rel_path
        if user is None or not pathname.endswith('.png'):
            return self._not_found(req, res, req.url)
        thumb = make_thumb_path(pathname[:-len('.png')])
        urlpath = jsrt.join('/', user, thumb)
        if not serve_static(req, res, self.cfg.datadir, urlpath):
            self._reset(res)
            self._not_found(req, res, '/thumb' + urlpath)

    # ----------------------------------------------------------- errors

    @staticmethod
    def _reset(res):
        keep = [h for h in res.headers
                if h[0] in ('Access-Control-Allow-Origin', 'X-XSS-Protection')]
        res.headers = keep
        res.status = 200

    def _not_found(self, req, res, url):
        if req.method in ('GET', 'HEAD'):
            res.status = 404
            res.headers.append(['Content-Type', 'text/plain'])
            body = jsrt.utf8('404 - ' + url)
            res.set('Content-Length', str(len(body)))
            res.body = b'' if req.method == 'HEAD' else body
            return res
        return self._error_page(res, 404, 'Cannot %s %s' % (req.method, url))

    @staticmethod
    def _error_page(res, status, msg):
        """finalhandler's production error page."""
        from .httpx import STATUS_TEXT
        body = ('<!DOCTYPE html>\n<html lang="en">\n<head>\n'
                '<meta charset="utf-8">\n<title>Error</title>\n</head>\n'
                '<body>\n<pre>' + msg.replace('&', '&amp;').replace('<', '&lt;')
                .replace('>', '&gt;') + '</pre>\n</body>\n</html>\n')
        res.status = status
        res.headers = [h for h in res.headers
                       if h[0] in ('Access-Control-Allow-Origin',
                                   'X-XSS-Protection')]
        res.set('Content-Security-Policy', "default-src 'self'")
        res.set('X-Content-Type-Options', 'nosniff')
        res.set('Content-Type', 'text/html; charset=utf-8')
        b = jsrt.utf8(body)
        res.set('Content-Length', str(len(b)))
        res.body = b
        return res
