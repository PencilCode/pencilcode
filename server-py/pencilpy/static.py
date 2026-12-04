"""express.static / send 0.16 for the few image and pdf files the backend
serves straight from the data directory."""
import os
import re
from urllib.parse import unquote

from . import jsrt
from .httpx import http_date, fresh

MIME = {
    'png': 'image/png', 'gif': 'image/gif', 'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg', 'ico': 'image/x-icon', 'bmp': 'image/x-ms-bmp',
    'pdf': 'application/pdf',
}


def serve_static(req, res, root, urlpath):
    """Try to serve root + urlpath.  Returns True if a response was made;
    False means 'fall through' (404)."""
    if req.method not in ('GET', 'HEAD'):
        return False
    try:
        decoded = unquote(urlpath, errors='strict')
    except UnicodeDecodeError:
        return False
    if '\x00' in decoded:
        return False
    if re.search(r'(?:^|[\\/])\.\.(?:[\\/]|$)', decoded):
        return False
    parts = [p for p in decoded.split('/') if p != '']
    # send ignores a dotfile only when it is the last path part; a dot
    # directory such as .thumb is served.
    if parts and parts[-1].startswith('.'):
        return False
    path = os.path.join(root, *parts) if parts else root
    if decoded.endswith('/'):
        return False                                 # index.html: not used
    try:
        st = os.stat(path)
    except OSError:
        return False
    if os.path.isdir(path):
        return False
    ext = path.rsplit('.', 1)[-1].lower() if '.' in os.path.basename(path) else ''
    mtime_ms = st.st_mtime_ns // 1000000
    res.set('Accept-Ranges', 'bytes')
    res.set('Cache-Control', 'public, max-age=0')
    res.set('Last-Modified', http_date(st.st_mtime_ns // 1000000000))
    etag = 'W/"%x-%x"' % (st.st_size, mtime_ms)
    res.set('ETag', etag)
    res.set('Content-Type', MIME.get(ext, 'application/octet-stream'))
    if fresh(req.headers, etag, res.get('Last-Modified')):
        res.status = 304
        for h in ('Content-Type', 'Content-Length', 'Content-Encoding'):
            res.remove(h)
        return True
    size = st.st_size
    start, end = 0, size - 1
    rng = req.get('range')
    if rng and size > 0:
        m = re.fullmatch(r'bytes=(\d*)-(\d*)', rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1) == '':
                n = int(m.group(2))
                start, end = max(0, size - n), size - 1
            else:
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            if start > end or start >= size:
                res.status = 416
                res.set('Content-Range', 'bytes */%d' % size)
                res.body = b''
                return True
            res.status = 206
            res.set('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
    res.set('Content-Length', str(end - start + 1 if size else 0))
    if req.method == 'HEAD':
        res.body = b''
        return True
    with open(path, 'rb') as f:
        f.seek(start)
        res.body = f.read(end - start + 1) if size else b''
    return True
