"""Request scenarios for difftest.py.  Each request is
(name, method, host, target, form-or-None, headers-or-None)."""
import os
import random

SITE = 'pencilcode.net'


def _users(datadir, n):
    names = sorted(d for d in os.listdir(datadir)
                   if os.path.isdir(os.path.join(datadir, d)) and
                   not d.startswith('.'))
    rnd = random.Random(7)
    rnd.shuffle(names)
    return names[:n]


def _files(datadir, user):
    base = os.path.join(datadir, user)
    out = []
    for d, dirs, files in os.walk(base):
        dirs[:] = sorted(x for x in dirs if not x.startswith('.'))
        for f in sorted(files):
            if f.startswith('.'):
                continue
            out.append(os.path.relpath(os.path.join(d, f), datadir))
    return out


def reads(datadir, nusers=40):
    R = []
    add = lambda *a: R.append(a)
    # root listing and the odd parameters
    for q in ('', '?prefix=a', '?prefix=ab&count=3', '?count=abc&prefix=zzz',
              '?count=0', '?count=2.5', '?count=-1', '?callback=foo.bar',
              '?callback=a-b%20c', '?prefix=../../etc', '?count=0x10'):
        add('root' + q, 'GET', SITE, '/load/' + q, None, None)
    add('root-nodir', 'GET', SITE, '/load/nosuchuser/x', None, None)
    add('share', 'GET', 'share.' + SITE, '/load/', None, None)
    add('share-prefix', 'GET', 'share.' + SITE, '/load/?prefix=a', None, None)
    for u in _users(datadir, nusers):
        host = u + '.' + SITE
        add('dir ' + u, 'GET', host, '/load/', None, None)
        add('dir-q ' + u, 'GET', host, '/load/?prefix=a&count=2', None, None)
        add('dir-cb ' + u, 'GET', host, '/load/?callback=cb', None, None)
        add('dir-inm ' + u, 'GET', host, '/load/', None, {'If-None-Match': '*'})
        add('home-dir ' + u, 'GET', host, '/home/', None, None)
        add('home-nodir ' + u, 'GET', host, '/home', None, None)
        add('run-missing ' + u, 'GET', host, '/home/nosuchfile', None, None)
        add('run-missing-html ' + u, 'GET', host, '/home/nosuch.html', None, None)
        add('run-missing-slash ' + u, 'GET', host, '/home/nosuch/', None, None)
        add('load-missing ' + u, 'GET', host, '/load/nosuchfile', None, None)
        add('load-missing-deep ' + u, 'GET', host, '/load/a/b/c', None, None)
        add('load-bad ' + u, 'GET', host, '/load/.hidden', None, None)
        add('code-missing ' + u, 'GET', host, '/code/nosuch', None, None)
        add('code-dir ' + u, 'GET', host, '/code/', None, None)
        for f in _files(datadir, u)[:12]:
            rel = f.split('/', 1)[1]
            add('load ' + f, 'GET', host, '/load/' + rel, None, None)
            add('load-etag ' + f, 'GET', host, '/load/' + rel, None,
                {'If-None-Match': 'W/"x"'})
            add('code ' + f, 'GET', host, '/code/' + rel, None, None)
            add('print ' + f, 'GET', host, '/print/' + rel, None, None)
            add('run ' + f, 'GET', host, '/home/' + rel, None, None)
            add('run2 ' + f, 'GET', host, '/run/' + rel, None, None)
            add('load-cb ' + f, 'GET', host, '/load/' + rel + '?callback=x', None, None)
    add('log', 'GET', SITE, '/log/', None, None)
    add('log-post', 'POST', SITE, '/log/', {'a': 'b'}, None)
    add('404', 'GET', SITE, '/nothing', None, None)
    add('404-q', 'GET', SITE, '/nothing?x=1', None, None)
    add('404-post', 'POST', SITE, '/nothing', {'a': 'b'}, None)
    add('load-case', 'GET', SITE, '/LOAD/', None, None)
    add('loadx', 'GET', SITE, '/loadx', None, None)
    add('thumb', 'GET', 'abc.' + SITE, '/thumb/x/y.png', None, None)
    add('static-miss', 'GET', 'abc.' + SITE, '/code/x/y.png', None, None)
    return R


def writes(datadir):
    R = []
    add = lambda *a: R.append(a)
    h = 'zenith.' + SITE
    k = 'kenny.' + SITE
    def save(name, host, path, **form):
        add(name, 'POST', host, '/save/' + path, form, None)
    save('new', h, 'first', data='pen red\nfd 100\n')
    add('load-new', 'GET', h, '/load/first', None, None)
    add('load-new-dir', 'GET', h, '/load/', None, None)
    save('overwrite', h, 'first', data='pen blue\n')
    save('latin1', h, 'latin', data='café')
    save('utf8', h, 'uni', data='café 中文 \U0001f600')
    add('load-uni', 'GET', h, '/load/uni', None, None)
    add('code-uni', 'GET', h, '/code/uni', None, None)
    add('load-latin', 'GET', h, '/load/latin', None, None)
    save('meta-js', h, 'prog.js', data='write 1', meta='{"type":"text/javascript"}')
    save('meta-html', h, 'page.html', data='<b>hi</b>', meta='{"html":"<i>x</i>","css":"b{color:red}"}')
    save('meta-default', h, 'dflt', data='x',
         meta='{"type":"text/coffeescript","libs":[{"name":"turtle","src":"//{site}/turtlebits.js"}]}')
    save('meta-bad', h, 'badmeta', data='x', meta='{nope')
    save('meta-num', h, 'nummeta', data='x', meta='5')
    save('meta-arr', h, 'arrmeta', data='x', meta='[1,2]')
    save('meta-float', h, 'floatmeta', data='x', meta='{"a":1.0,"b":1e21,"c":0.1,"d":[1.50,-0]}')
    save('meta-intkey', h, 'intkey', data='x', meta='{"b":1,"2":2,"1":3}')
    save('meta-html-nodata', h, 'nodata.html', meta='{"html":"<b>x</b>"}')
    save('meta-html-emptydata', h, 'emptydata.html', data='', meta='{"html":"<b>x</b>"}')
    for f in ('prog.js', 'page.html', 'floatmeta', 'intkey', 'emptydata.html',
              'dflt', 'nummeta', 'arrmeta'):
        add('load ' + f, 'GET', h, '/load/' + f, None, None)
        add('run ' + f, 'GET', h, '/home/' + f, None, None)
        add('print ' + f, 'GET', h, '/print/' + f, None, None)
        add('code ' + f, 'GET', h, '/code/' + f, None, None)
    save('subdir', h, 'dir/sub/f', data='x')
    add('load-subdir', 'GET', h, '/load/dir/', None, None)
    add('home-subdir', 'GET', h, '/home/dir/sub/', None, None)
    add('home-subdir-noslash', 'GET', h, '/home/dir', None, None)
    save('mv', h, 'moved', source='zenith/first', mode='mv')
    save('mv-exists', h, 'latin', source='zenith/uni', mode='mv')
    save('mv-nosrc', h, 'x2', mode='mv')
    save('cp', h, 'copied', source='zenith/uni')
    save('cp-dir', h, 'dircopy', source='zenith/dir')
    save('cp-dir-again', h, 'dircopy', source='zenith/dir')
    save('mv-dir', h, 'dirmoved', source='zenith/dircopy', mode='mv')
    save('src-missing', h, 'zz', source='nonesuch')
    save('src-bad', h, 'zz', source='../x')
    save('both', h, 'zz', data='a', source='zenith/uni')
    save('rm', h, 'copied')
    save('rm-empty', h, 'uni', data='')
    save('rmtree', h, 'dir', mode='rmtree')
    save('rmtree-data', h, 'dir', mode='rmtree', data='x')
    save('badmode', h, 'zz', mode='append', data='x')
    save('bad-name', h, 'bad%20name', data='x')
    save('bad-dot', h, '.hidden', data='x')
    save('bad-top', h, '', data='x')
    save('big', h, 'big', data='x' * (1024 * 1024 + 1))
    save('bigok', h, 'bigok', data='x' * (1024 * 1024))
    save('bigemoji', h, 'bigemoji', data='\U0001f600' * (524289))
    save('cond-old', h, 'moved', data='z', conditional='2000-01-01')
    save('cond-ms', h, 'moved', data='z', conditional='1700000000000')
    save('cond-future', h, 'moved', data='z2', conditional='2100-01-01')
    save('thumb', h, 'withthumb', data='x',
         thumbnail='data:image/png;base64,iVBORw0KGgo=')
    add('load-thumbdir', 'GET', h, '/load/', None, None)
    save('cp-thumb', h, 'copied2', source='zenith/withthumb')
    save('mv-thumb', h, 'moved4', source='zenith/withthumb', mode='mv')
    add('thumb-get', 'GET', h, '/thumb/moved4.png', None, None)
    add('thumb-get-png', 'GET', h, '/code/moved4.png', None, None)
    save('thumb-bad', h, 'withthumb', data='x2', thumbnail='nope')
    add('load-thumbdir2', 'GET', h, '/load/', None, None)
    # file parameter and path forms
    save('fileparam', h, '', file='viaparam', data='x')
    save('fileparam-sub', h, '', file='a/b/c', data='x')
    save('fileparam-self', h, '', file='../zenith/viaself', data='x')
    # query-string forms
    add('get-save', 'GET', h, '/save/viaget?data=hello', None, None)
    add('get-save-dup', 'POST', h, '/save/dup?data=fromquery', {'data': 'frombody'}, None)
    # keys
    save('setkey', k, '', mode='setkey', data='abc')
    save('setkey-noauth', k, 'locked', data='x')
    save('save-badkey', k, 'locked', data='x', key='wrong')
    save('save-key', k, 'locked', data='x', key='abc')
    save('save-prefixkey', k, 'locked2', data='x', key='abcDEF')
    save('save-keysuffix-slash', k, 'locked3', data='x', key='abc/zzz')
    save('setkey-change', k, '', mode='setkey', data='def', key='abc')
    save('setkey-wrongold', k, '', mode='setkey', data='ghi', key='abc')
    save('save-oldkey', k, 'locked4', data='x', key='abc')
    save('setkey-clear', k, '', mode='setkey', key='def')
    save('setkey-same', k, '', mode='setkey', data='q', key='q')
    save('setkey-sub', k, 'sub/x', mode='setkey', data='q')
    save('setkey-emptyunset', 'fresh1.' + SITE, '', mode='setkey', data='')
    save('setkey-newuser', 'brandnew.' + SITE, '', mode='setkey', data='pw')
    save('newuser-upper', 'BigUser.' + SITE, 'x', data='x')
    save('newuser-aaa', 'aaaaaa.' + SITE, 'x', data='x')
    save('newuser-bad', 'a.' + SITE, 'x', data='x')
    save('newuser-ok', 'zzqquser.' + SITE, 'x', data='x')
    save('mv-key-src', k, 'moved2', source='zenith/moved', mode='mv')
    save('mv-key-ok', h, 'moved3', source='kenny/locked', mode='mv', key='x')
    for f in ('locked', 'locked2', 'moved2', 'moved3'):
        add('loadk ' + f, 'GET', k, '/load/' + f, None, None)
    add('load-auth', 'GET', k, '/load/', None, None)
    add('root-after', 'GET', SITE, '/load/?prefix=zenith', None, None)
    add('save-nodomain', 'POST', SITE, '/save/x', {'data': 'x'}, None)
    add('big-post-type', 'POST', h, '/save/ctype', None, None)
    return R


def fuzz(n=300, seed=11):
    """Random meta/html/css/lib combinations: exercises wrapTurtle, print and
    the META format on both servers."""
    import json as _json
    rnd = random.Random(seed)
    frags = ['', '<b>x</b>', '<!doctype html>', '<!DOCTYPE html>', '<html>',
             '<head>', '</head>', '<head><title>t</title></head>', '<body>',
             '<body class="a">', '<!-- c -->', '<!--x-y-->', '<script>1</script>',
             '<style>a{}</style>', '<link rel=x href=y>', '<meta charset=u>',
             'text', '  \n', '\n', '<title>q</title>', '<TITLE>Q</TITLE>',
             '<base href="x">', '<div>', '</html>', '<html lang="en">']
    csss = ['', '', 'b{color:red}', ' ', 'p { x: "y" }\n']
    types = [None, 'text/javascript', 'text/x-python', 'text/coffeescript',
             'text/html', 'application/x', 'JavaScript', 'text/x-pencilcode']
    datas = ['', 'pen red', 'fd 100\n', 'café', '中', 'a\n  b\n    c',
             '<x> & "y"', '  \n  ', 'META@ @META', '###', "'" * 3, '*/',
             '\U0001f600', 'tab\there', 'x' * 50]
    libsets = [None, [], [{'name': 'a', 'src': '//{site}/x.js'}],
               [{'name': 'a', 'src': 'http://e.com/x.js',
                 'attrs': {'async': '1', 'k': '<"&>'}}],
               [{'src': '//{site}/y.coffee'}, {'src': '//{site}/z.js'}],
               [{'name': 'n'}], 'ab', 0]
    R = []
    h = 'fuzzer.' + SITE
    for i in range(n):
        meta = {}
        t = rnd.choice(types)
        if t:
            meta['type'] = t
        if rnd.random() < 0.7:
            meta['html'] = ''.join(
                rnd.choice(frags) + rnd.choice(['', '\n', ' '])
                for _ in range(rnd.randint(0, 5)))
        c = rnd.choice(csss)
        if c:
            meta['css'] = c
        lb = rnd.choice(libsets)
        if lb is not None:
            meta['libs'] = lb
        if rnd.random() < 0.15:
            meta['encoding'] = rnd.choice(
                ['utf8', 'binary', 'ascii', 'hex', 'bogus'])
        if rnd.random() < 0.3:
            meta['extra'] = [1, 2.5, None, True, {'z': 'w'}]
        name = 'f%d%s' % (i, rnd.choice(
            ['', '.js', '.html', '.py', '.css', '.txt', '.coffee']))
        form = {'data': rnd.choice(datas), 'meta': _json.dumps(meta)}
        R.append(('fz-save ' + name, 'POST', h, '/save/' + name, form, None))
        for fmt in ('load', 'home', 'print', 'code'):
            R.append(('fz-%s %s' % (fmt, name), 'GET', h,
                      '/%s/%s' % (fmt, name), None, None))
    return R


def deviations():
    """Requests where the Python server intentionally differs."""
    R = []
    add = lambda *a: R.append(a)
    return R


def build(name, datadir):
    if name == 'reads':
        return reads(datadir)
    if name == 'writes':
        return writes(datadir)
    if name == 'fuzz':
        return fuzz()
    if name == 'all':
        return reads(datadir) + writes(datadir)
    return reads(datadir, 5)
