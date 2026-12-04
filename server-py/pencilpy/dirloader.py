"""Port of server/dirloader.js: a listing of one directory, sorted by
modification time (newest first), with a cache for the root and share sites."""
import os
import stat as stat_mod
import threading
import time

from . import jsrt


def now_ms():
    return int(time.time() * 1000)


def make_thumb_path(filename):
    return jsrt.join(jsrt.dirname(filename), '.thumb/',
                     jsrt.basename(filename) + '.png')


def encode_stat(name, st, itempath):
    mode = st.st_mode
    modestr = ''
    if stat_mod.S_ISDIR(mode):
        modestr += 'd'
    if mode & 0o400:
        modestr += 'r'
    if mode & 0o200:
        modestr += 'w'
    if mode & 0o100:
        modestr += 'x'
    return {
        'name': name,
        'thumbnail': os.path.exists(make_thumb_path(itempath)),
        'mode': modestr,
        'size': st.st_size,
        'mtime': st.st_mtime_ns // 1000000,
    }


def _sort_key(rec):
    # later first, then alphabetical
    return (-rec['mtime'], rec['name'])


class DirLoader(object):
    def __init__(self, path):
        self.path = path
        self.list = []          # sorted by modification time, newest first
        self.map = {}
        self.rebuild_time = 0
        self.rebuild_ms = 0
        self.lock = threading.RLock()

    def rebuild(self):
        """Re-read the directory and replace the cache.  Returns True if the
        directory could be read."""
        with self.lock:
            start = now_ms()
            try:
                names = os.listdir(self.path)
            except OSError:
                return False
            newmap = {}
            for name in names:
                if name[0] == '.':
                    continue
                itempath = jsrt.join(self.path, name)
                try:
                    st = os.stat(itempath)
                except OSError:
                    continue      # errors are treated as non-existent files
                newmap[name] = encode_stat(name, st, itempath)
            merged = {}
            last = names[-1] if names else None
            for n in names:
                latest = _newest(newmap.get(n), self.map.get(n))
                if latest:
                    merged[n] = latest
            # Do not delete records that are newer than startTime.  (The
            # original assigns through a stale loop variable: the record is
            # filed under the last directory name.  Kept as is.)
            for rec in self.list:
                if (last is not None and rec['name'] not in merged and
                        rec['mtime'] > start):
                    merged[last] = rec
            lst = list(merged.values())
            lst.sort(key=_sort_key)
            self.list = lst
            self.map = merged
            self.rebuild_time = now_ms()
            self.rebuild_ms = self.rebuild_time - start
            return True

    def age(self):
        return now_ms() - self.rebuild_time

    def update(self, name):
        """Re-stat one entry and refresh it in the cache."""
        with self.lock:
            itempath = jsrt.join(self.path, name)
            obj = None
            # name may not escape this directory.
            if (itempath == self.path or
                    not itempath.startswith(self.path.rstrip('/') + '/')):
                obj = None
            else:
                try:
                    obj = encode_stat(name, os.stat(itempath), itempath)
                except OSError:
                    obj = None
            self._update_object(name, obj)

    def _update_object(self, name, obj):
        old = self.map.get(name)
        if old is not None:
            if obj is not None and old['mtime'] == obj['mtime']:
                return
            if obj is None:
                self.list = [r for r in self.list if r is not old]
                del self.map[name]
                return
            self.list = [r for r in self.list if r is not old]
        if obj is None:
            return
        self.map[name] = obj
        self.list.append(obj)
        self.list.sort(key=_sort_key)

    def read_prefix(self, prefix, count):
        """At most `count` items: an exact match first, then the most recent
        prefix matches.  count is a float (it can be NaN)."""
        result = []
        ex = 1 if prefix in self.map else 0
        j = 0
        while result.__len__() + ex < count and j < len(self.list):
            obj = self.list[j]
            name = obj['name']
            if name == prefix:
                ex = 0
                result.insert(0, obj)
            elif len(name) > len(prefix) and name[:len(prefix)] == prefix:
                result.append(obj)
            j += 1
        if ex:
            result.insert(0, self.map[prefix])
        return result


def _newest(r1, r2):
    if not r1:
        return r2
    if not r2:
        return r1
    if r2['mtime'] > r1['mtime']:
        return r2
    return r1
