"""Port of server/save.js: POST /save/<file>.

Behavior matches the Node server, with two input checks added:
 * mode=setkey rejects a new key containing '/' or NUL (a key is stored as a
   file name inside the user's .key directory);
 * a saved file name must stay inside the owner's own directory.
"""
import base64
import binascii
import calendar
import os
import re
import shutil
import sys
import time

from . import filemeta, filetype, jsrt
from .dirloader import make_thumb_path, now_ms
from .jsrt import ImmediateReturn, JSError, error_exit, truthy

_NAME_RE = re.compile(r'[A-Za-z]\w{2,}\Z', re.ASCII)
_FILE_RE = re.compile(r'(?:[\w][\w.\-]*)(?:/[\w][\w.\-]*)*/?\Z', re.ASCII)
_FILE1_RE = re.compile(r'(?:[\w][\w.\-]*)(?:/[\w][\w.\-]*)+/?\Z', re.ASCII)
_TOPDIR_RE = re.compile(r'[\w][\w\\\-]*/?\Z', re.ASCII)
_USER_OF_RE = re.compile(r'([\w][\w.\-]*)(?:/[\s\S]*)?\Z', re.ASCII)


# ------------------------------------------------------------ utils.js

class Utils(object):
    def __init__(self, cfg):
        self.cfg = cfg

    def validate_user_name(self, user):
        if user and not _NAME_RE.match(user):
            error_exit('Bad username ' + user)

    @staticmethod
    def is_file_name_valid(filename, needone):
        return bool((_FILE1_RE if needone else _FILE_RE).match(filename))

    def make_absolute(self, filename):
        absfile = jsrt.join(self.cfg.datadir, filename)
        if not absfile.startswith(self.cfg.datadir):
            error_exit('Illegal filename ' + filename)
        return jsrt.resolve(absfile)

    def abs_thumb_path(self, filename):
        return self.make_absolute(make_thumb_path(filename))

    def key_dir(self, user):
        return jsrt.resolve(jsrt.join(self.cfg.datadir, user, '.key'))

    def user_home_dir(self, user):
        return jsrt.resolve(jsrt.join(self.cfg.datadir, user))

    def root_cache_name(self):
        return jsrt.join(self.cfg.cachedir, 'rootcache')

    @staticmethod
    def is_present(filename, fileordir=None):
        # Note: with no type argument the original always answers false.
        try:
            st = os.stat(filename)
        except OSError:
            return False
        if fileordir == 'file' and os.path.isfile(filename):
            return True
        if fileordir == 'dir' and os.path.isdir(filename):
            return True
        return False


# ------------------------------------------------------------- helpers

def remove_tree(path):
    """fsExtra.removeSync: rm -rf."""
    try:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def mkdirs(path):
    os.makedirs(path, exist_ok=True)


def copy_sync(src, dst):
    if os.path.isdir(src):
        shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True,
                        copy_function=shutil.copyfile)
        for root, dirs, files in os.walk(src):
            rel = os.path.relpath(root, src)
            for n in dirs + files:
                s = os.path.join(root, n)
                d = os.path.normpath(os.path.join(dst, rel, n))
                if not os.path.islink(s):
                    os.chmod(d, os.stat(s).st_mode & 0o7777)
        os.chmod(dst, os.stat(src).st_mode & 0o7777)
    else:
        shutil.copyfile(src, dst)
        os.chmod(dst, os.stat(src).st_mode & 0o7777)


def parse_js_date(s):
    """new Date(s) for the formats that matter; returns ms or NaN.
    (The editor sends a bare millisecond count, which V8 parses as NaN.)"""
    s = s.strip()
    m = re.fullmatch(
        r'(\d{4})(?:-(\d\d)(?:-(\d\d))?)?'
        r'(?:T(\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,3})\d*)?)?'
        r'(Z|[+-]\d\d:\d\d)?)?', s)
    if m:
        y, mo, d, hh, mm, ss, ms, tz = m.groups()
        t = calendar.timegm((int(y), int(mo or 1), int(d or 1), int(hh or 0),
                             int(mm or 0), int(ss or 0)))
        t = t * 1000 + int((ms or '0').ljust(3, '0'))
        if tz and tz != 'Z':
            sign = 1 if tz[0] == '+' else -1
            t -= sign * (int(tz[1:3]) * 60 + int(tz[4:6])) * 60000
        return float(t)
    if re.fullmatch(r'\d{1,6}', s):
        return float(calendar.timegm((int(s), 1, 1, 0, 0, 0)) * 1000)
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(s).timestamp() * 1000
    except (TypeError, ValueError, IndexError):
        return float('nan')


class Saver(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.u = Utils(cfg)
        here = os.path.dirname(os.path.abspath(__file__))
        self._badfiles = (os.path.join(here, 'bad-words.txt'),
                          os.path.join(here, 'bad-substrings.txt'))

    # --------------------------------------------------------- fs wrappers

    def try_write(self, absfile, data):
        try:
            with open(absfile, 'wb') as f:
                f.write(data)
        except OSError:
            error_exit('Error writing file: ' + absfile)

    def try_mkdirs(self, absfile):
        try:
            mkdirs(jsrt.dirname(absfile))
        except OSError:
            error_exit('Could not create dir: ' + jsrt.dirname(absfile))

    def try_remove(self, absfile):
        try:
            remove_tree(absfile)
        except OSError:
            error_exit('Could not remove: ' + absfile)
        try:
            self.remove_dirs(jsrt.dirname(absfile))
        except OSError:
            pass

    @staticmethod
    def remove_dirs(start):
        d = start
        while True:
            try:
                os.rmdir(d)
            except OSError:
                break
            nd = jsrt.dirname(d)
            if nd == d:
                break
            d = nd

    @staticmethod
    def touch_user_dir(userdir):
        try:
            os.utime(userdir, None)
        except (OSError, TypeError):
            pass

    # ----------------------------------------------------------- keys

    def is_valid_key(self, user, key):
        keydir = self.u.key_dir(user)
        if not self.u.is_present(keydir, 'dir'):
            return True
        keys = os.listdir(keydir)
        if not keys:
            return True
        if key:
            for k in keys:
                if key.startswith(k[1:]):
                    return True
        return False

    def do_set_key(self, user, oldkey, newkey):
        if oldkey == newkey:
            return
        # A key is stored as a file name, so it cannot contain a path
        # separator or NUL.
        if newkey and re.search(r'[/\x00]', newkey):
            error_exit('Invalid password.')
        keydir = self.u.key_dir(user)
        if not os.path.exists(keydir):
            self.check_reserved_user(user)
            mkdirs(keydir)
        if oldkey:
            for k in os.listdir(keydir):
                if oldkey.startswith(k[1:]):
                    os.unlink(os.path.join(keydir, k))
        if newkey:
            keyfile = jsrt.join(keydir, 'k' + newkey)
            # The key file must be directly inside the key directory.
            if os.path.dirname(keyfile) != keydir:
                error_exit('Invalid password.')
            with open(keyfile, 'wb'):
                pass

    # --------------------------------------------------- reserved names

    @staticmethod
    def letter_complexity(s):
        maxcount = uniq = dup = 0
        last = None
        count = {}
        for c in s:
            if c not in count:
                uniq += 1
                count[c] = 0
            count[c] += 1
            maxcount = max(count[c], maxcount)
            if c == last:
                dup += 1
            last = c
        return uniq and (uniq / (maxcount + dup))

    def check_reserved_user(self, user):
        datadir = jsrt.resolve(self.cfg.datadir)
        if os.path.exists(jsrt.join(datadir, user)):
            return
        if user != user.lower():
            error_exit('Username should be lowercase.')
        normalized = user.lower()
        if os.path.exists(jsrt.join(datadir, normalized)):
            error_exit('Username is reserved.')
        if self.letter_complexity(normalized) <= 1:
            error_exit('Username is reserved.')
        # The original's leetspeak translate() never changes anything (it
        # assigns to indexes of a String object), so only the lowercase
        # name is ever checked.
        with open(self._badfiles[0], encoding='utf-8') as f:
            badwords = f.read().split('\n')
        with open(self._badfiles[1], encoding='utf-8') as f:
            badsubs = f.read().split('\n')
        for w in badwords:
            if len(w) > 0 and normalized == w:
                error_exit('Username is reserved.')
        for w in badsubs:
            if len(w) > 0 and w in normalized:
                error_exit('Username is reserved.')

    # ----------------------------------------------------------- handler

    def handle_save(self, req, res):
        try:
            self._save(req, res)
        except ImmediateReturn as e:
            res.json(e.jsonObj)
        except JSError:
            res.json(jsrt.UNDEF)      # res.json(undefined): empty body
        except Exception as e:                      # any other Error
            sys.stderr.write('save: unexpected %r\n' % (e,))
            res.json(jsrt.UNDEF)

    def _save(self, req, res):
        u = self.u
        data = req.param('data')
        meta = req.param('meta')
        thumbnail = req.param('thumbnail')
        sourcefile = req.param('source')
        mode = req.param('mode')
        conditional = req.param('conditional')
        key = req.param('key')
        sourcekey = req.param('sourcekey', key)

        user = res.owner
        filename = req.param('file', filename_from_uri(req))

        try:
            remove_tree(u.root_cache_name())
        except OSError:
            pass

        if data and sourcefile:
            error_exit('Cannot supply both data and source')

        if mode:
            if mode == 'mv':
                if not sourcefile:
                    error_exit('No source specified for mv')
            elif mode == 'setkey':
                if not data and sourcefile:
                    error_exit('Invalid parameters specified for setkey')
            elif mode == 'rmtree':
                if data or sourcefile:
                    error_exit('Either data or source specified for rmtree')
            else:
                error_exit('Unknown mode type')

        if conditional:
            conditional = parse_js_date(conditional)

        userdir = None
        if user:
            u.validate_user_name(user)
            filename = jsrt.join(user, filename)
            userdir = u.user_home_dir(user)
            # The joined name must stay inside the owner's own directory.
            if filename.split('/')[0] != user:
                error_exit('Bad filename ' + filename)

        topdir = False
        if not u.is_file_name_valid(filename, True):
            if (mode == 'setkey' or
                    ((not data and (mode == 'rmtree' or mode == 'mv' or
                                    not sourcefile)) and
                     _TOPDIR_RE.match(filename))):
                topdir = True
            else:
                error_exit('Bad filename ' + filename)

        if meta is not None:
            try:
                meta = jsrt.json_parse(meta)
            except (ValueError, RecursionError):
                error_exit('Malformed json meta: ' + meta)

        if filetype.is_default_meta(meta):
            meta = None

        absfile = u.make_absolute(filename)
        absthumb = u.abs_thumb_path(filename)

        # The supplied key must match the user's key.
        if not self.is_valid_key(user, key):
            msg = 'Incorrect password.' if key else 'Password protected.'
            res.json({'error': msg, 'needauth': 'key'})
            return

        if mode == 'setkey':
            if not topdir:
                error_exit('Can only set key on a top-level user directory.')
            try:
                self.do_set_key(user, key, data)
            except ImmediateReturn:
                raise
            except OSError:
                raise JSError('fs error in setkey')
            res.json({'keyset': user} if data else {'keycleared': user})
            return

        # copy / move
        if sourcefile:
            if not _FILE_RE.match(sourcefile):
                error_exit('Bad source filename: ' + sourcefile)
            m = _USER_OF_RE.match(sourcefile)
            sourceuser = m.group(1) if m else None

            abs_source = u.make_absolute(sourcefile)
            abs_source_thumb = u.abs_thumb_path(sourcefile)
            source_thumb_exists = os.path.exists(abs_source_thumb)
            if not os.path.exists(abs_source):
                error_exit('Source file does not exist. ' + sourcefile)

            if topdir and not os.path.isdir(abs_source):
                error_exit('Bad filename. ' + filename)

            if mode == 'mv':
                if not self.is_valid_key(sourceuser, sourcekey):
                    msg = ('Source password protected.' if not key
                           else 'Incorrect source password.')
                    res.json({'error': msg, 'auth': 'key'})
                    return

            parent = jsrt.dirname(absfile)
            if not os.path.exists(parent) or not os.path.isdir(parent):
                self.check_reserved_user(user)
                self.try_mkdirs(absfile)

            if source_thumb_exists:
                self.try_mkdirs(absthumb)

            if mode == 'mv':
                if os.path.exists(absfile):
                    error_exit('Cannot replace existing file: ' + filename)
                try:
                    os.rename(abs_source, absfile)
                    if source_thumb_exists:
                        os.rename(abs_source_thumb, absthumb)
                        self.remove_dirs(jsrt.dirname(abs_source_thumb))
                    self.remove_dirs(jsrt.dirname(abs_source))
                    # (is_present without a type is always false: the
                    # original never removed .key here either.)
                    if u.is_present(jsrt.join(absfile, '.key')):
                        remove_tree(jsrt.join(absfile, '.key'))
                except OSError:
                    error_exit('Could not move ' + sourcefile + ' to ' +
                               filename)
            else:
                try:
                    if u.is_present(abs_source, 'dir'):
                        if os.path.exists(absfile):
                            error_exit('Cannot overwrite existing directory ' +
                                       filename)
                        copy_sync(abs_source, absfile)
                        if u.is_present(jsrt.join(absfile, '.key')):
                            remove_tree(jsrt.join(absfile, '.key'))
                    else:
                        copy_sync(abs_source, absfile)
                        if source_thumb_exists:
                            copy_sync(abs_source_thumb, absthumb)
                except ImmediateReturn:
                    # As in the Node server, any error inside this block is
                    # reported as a failed copy.
                    error_exit('Could not copy ' + sourcefile + ' to ' +
                               filename)
                except Exception:
                    error_exit('Could not copy ' + sourcefile + ' to ' +
                               filename)

            self.touch_user_dir(userdir)
            res.json({'saved': '/' + filename})
            return

        # conditional
        if conditional:
            if os.path.exists(absfile):
                mtime = os.stat(absfile).st_mtime_ns // 1000000
                if conditional == conditional and mtime > conditional:
                    res.json({'error': 'Did not overwrite newer file.',
                              'newer': mtime})
                    return

        # delete
        if not data and not (truthy(meta) and isinstance(meta, dict) and
                             (truthy(meta.get('html')) or
                              truthy(meta.get('css')))):
            if os.path.exists(absthumb):
                self.try_remove(absthumb)
            if os.path.exists(absfile):
                self.try_remove(absfile)
            if userdir != absfile:
                self.touch_user_dir(userdir)
            res.json({'deleted': filename})
            return

        # With no data parameter at all (None) the original dies here on
        # data.length and answers with an empty body.
        if data is None:
            raise JSError("Cannot read property 'length' of null", 'TypeError')
        if jsrt.utf16_len(data) > 1024 * 1024:
            error_exit('Data too large.')

        parent = jsrt.dirname(absfile)
        if not os.path.exists(parent) or not os.path.isdir(parent):
            self.check_reserved_user(user)
            self.try_mkdirs(absfile)

        content = filemeta.print_meta_string(
            data, meta, filetype.mime_for_filename(filename))
        self.try_write(absfile, content)

        if thumbnail and thumbnail.startswith('data:image/png;base64,'):
            b64 = thumbnail[len('data:image/png;base64,'):]
            self.try_mkdirs(absthumb)
            self.try_write(absthumb, _b64decode(b64))
        else:
            self.try_remove(absthumb)

        st = os.stat(absfile)
        self.touch_user_dir(userdir)
        res.json({'saved': '/' + filename,
                  'mtime': st.st_mtime_ns // 1000000,
                  'size': st.st_size})


def _b64decode(s):
    t = re.sub(r'[^A-Za-z0-9+/\-_]', '', s).replace('-', '+').replace('_', '/')
    try:
        return base64.b64decode(t + '=' * (-len(t) % 4))
    except (binascii.Error, ValueError):
        return b''


def filename_from_uri(req):
    path = req.rel_path
    if not path or path[0] != '/':
        return path
    return path[1:]
