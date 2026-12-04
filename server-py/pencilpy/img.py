"""Port of wsgi/img.py: GET /img/<name> redirects to an image URL.

The Python 2 original looked a name up in a cache directory of saved
redirects ($cachedir/img/<normalized name>) and otherwise scraped Google Image
search, saving the result.  The scraper no longer works (the newest cache
entry is from 2020), so this version only does the cache lookup and keeps the
same fallback image.  Names that are not cached redirect to the fallback.
"""
import os
import re

FALLBACK = 'http://pencilcode.net/image/vpencil-20-64.png'
_KEEP = set('-. /_,;')
_SPLIT = re.compile(r'[- /_,;]+')


def normname(name):
    safe = ''.join(c for c in name
                   if (c.isascii() and c.isalnum()) or c in _KEEP)
    safe = _SPLIT.sub('-', safe).strip('-')
    safe = re.sub(r'^s-', '', safe)
    safe = re.sub(r'^((?:[^-]+-)?)t(?:ransparent)?-', r'\1trans-', safe)
    safe = re.sub(r'\.jpg\Z', '.jpeg', safe)
    return safe.lower()


def filename_from_uri(uri):
    """The path after the first segment (/img/), query removed."""
    parts = [p for p in uri.split('?', 1)[0].split('/') if p]
    return '/'.join(parts[1:])


def lookup(cachedir, request_uri):
    """-> the redirect URL for a request path."""
    from urllib.parse import unquote
    filename = normname(unquote(filename_from_uri(request_uri)))
    m = re.match(r'(?i)(https?:)//?([^/]+/.*)\Z', filename)
    if m:       # (cannot happen: normname removes ':' and '/')
        return m.group(1) + '//' + m.group(2)
    path = os.path.join(cachedir, 'img', filename)
    if os.path.isfile(path):
        with open(path, 'rb') as f:
            url = f.read().decode('utf-8', 'replace')
        url = url.replace('\r', '').replace('\n', '')
        if url:
            return url
    return FALLBACK


def handle_img(req, res, cfg):
    url = lookup(cfg.cachedir, req.url)
    if req.get('origin') is not None and not url.startswith('/proxy/'):
        url = '/proxy/' + url
    res.status = 302
    res.headers.append(['Access-Control-Allow-Origin', '*'])
    res.headers.append(['Location', url.encode('utf-8').decode('latin1')])
    res.headers.append(['Content-Length', '0'])
    res.body = b''
