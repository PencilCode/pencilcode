"""The socket.io reflector (replaces server/socket.js + dynamic.io).

Every event a client emits is re-emitted to every client connected to the same
namespace (optionally only those that joined the same ?room=).  Namespaces are
per virtual host: a connection whose Host header equals --main-host uses the
bare namespace name, any other host gets its own namespace.

Wire protocol: Engine.IO v3 (EIO=3) carrying the socket.io v1/v2 packet
format, which is what the bundled socket.io-client 1.x speaks.  Transports:
long-polling (binary or base64 payloads) and WebSocket, with the usual
polling -> websocket upgrade.  Standard library only (asyncio).

    python3 -m pencilpy.reflector --port 8811 --main-host pencilcode.net
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import struct
import sys
import time
from urllib.parse import parse_qs, urlsplit

from . import jsrt

PING_INTERVAL = 25.0
PING_TIMEOUT = 60.0
MAX_BODY = 100 * 1000 * 1000
WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


def new_sid():
    return base64.b64encode(os.urandom(15)).decode().replace('/', '_').replace('+', '-')


# ------------------------------------------------------ engine.io payloads

def encode_payload(packets, binary):
    """packets: list of ('s', text) or ('b', bytes starting with type byte)."""
    out = bytearray()
    for kind, data in packets:
        if binary:
            raw = data.encode('utf-8') if kind == 's' else data
            out.append(0 if kind == 's' else 1)
            out.extend(int(c) for c in str(len(raw)))
            out.append(255)
            out.extend(raw)
        else:
            # String payloads carry each text packet UTF-8 encoded into
            # Latin-1 characters (so the length is in bytes), and the whole
            # body is then UTF-8 on the wire.
            text = (data.encode('utf-8').decode('latin1') if kind == 's'
                    else 'b' + chr(data[0] + 48) +
                    base64.b64encode(data[1:]).decode())
            out.extend((str(len(text)) + ':' + text).encode('utf-8'))
    return bytes(out)


def decode_payload(body):
    """-> list of ('s', text) / ('b', bytes with type byte first)."""
    packets = []
    if body[:1] in (b'\x00', b'\x01'):
        i = 0
        while i < len(body):
            kind = body[i]
            i += 1
            n = 0
            while body[i] != 255:
                n = n * 10 + body[i]
                i += 1
            i += 1
            chunk = body[i:i + n]
            i += n
            packets.append(('s', chunk.decode('utf-8', 'replace')) if kind == 0
                           else ('b', chunk))
        return packets
    text = body.decode('utf-8', 'replace')
    i = 0
    while i < len(text):
        j = text.index(':', i)
        n = int(text[i:j])
        k = j + 1 + n
        packets.append(parse_text_packet(text[j + 1:k]))
        i = k
    return packets


def parse_text_packet(text):
    if text[:1] == 'b':
        return ('b', bytes([ord(text[1]) - 48]) + base64.b64decode(text[2:]))
    try:
        text = text.encode('latin1').decode('utf-8', 'replace')
    except UnicodeEncodeError:
        pass
    return ('s', text)


# ----------------------------------------------------- socket.io packets

class SioError(Exception):
    pass


def sio_decode(text):
    """-> dict(type, nsp, id, data, attachments)"""
    if not text:
        raise SioError('empty')
    t = int(text[0])
    i = 1
    p = {'type': t, 'nsp': '/', 'id': None, 'data': None, 'attachments': 0}
    if t in (5, 6):
        j = text.index('-', i)
        p['attachments'] = int(text[i:j])
        i = j + 1
    if text[i:i + 1] == '/':
        j = text.find(',', i)
        if j == -1:
            j = len(text)
        p['nsp'] = text[i:j]
        i = j + 1
    m = re.compile(r'\d+').match(text, i)
    if m:
        p['id'] = int(m.group(0))
        i = m.end()
    if i < len(text):
        p['data'] = jsrt.json_parse(text[i:])
    return p


def _deconstruct(obj, atts):
    if isinstance(obj, (bytes, bytearray)):
        atts.append(bytes(obj))
        return {'_placeholder': True, 'num': len(atts) - 1}
    if isinstance(obj, list):
        return [_deconstruct(x, atts) for x in obj]
    if isinstance(obj, dict):
        return {k: _deconstruct(v, atts) for k, v in obj.items()}
    return obj


def _reconstruct(obj, atts):
    if isinstance(obj, list):
        return [_reconstruct(x, atts) for x in obj]
    if isinstance(obj, dict):
        if obj.get('_placeholder') is True and 'num' in obj:
            return atts[int(obj['num'])]
        return {k: _reconstruct(v, atts) for k, v in obj.items()}
    return obj


def encode_event(nsp, args):
    """-> list of engine packets for an EVENT / BINARY_EVENT."""
    atts = []
    data = _deconstruct(args, atts)
    head = ('5%d-' % len(atts) if atts else '2')
    if nsp != '/':
        head += nsp + ','
    packets = [('s', '4' + head + jsrt.json_stringify(data))]
    for a in atts:
        packets.append(('b', b'\x04' + a))
    return packets


# ------------------------------------------------------------ the server

class Sock(object):
    """One client's membership in one namespace."""
    def __init__(self, session, nspkey, name):
        self.session = session
        self.nspkey = nspkey
        self.name = name
        self.rooms = set()


class Session(object):
    def __init__(self, server, sid, host, query, transport):
        self.server = server
        self.sid = sid
        self.host = host
        self.query = query
        self.transport = transport       # 'polling' or 'websocket'
        self.upgraded = transport == 'websocket'
        self.queue = []                  # engine packets waiting for a poll
        self.poll = None                 # waiting GET: asyncio.Future
        self.ws = None                   # StreamWriter of the websocket
        self.closed = False
        self.socks = {}                  # namespace name -> Sock
        self.pending = None              # binary event waiting for parts
        self.last_pong = time.time()
        self.task = None

    # --- sending
    def send(self, packets):
        if self.closed:
            return
        if self.ws is not None and self.upgraded:
            for kind, data in packets:
                self.ws_write(1 if kind == 's' else 2,
                              data.encode('utf-8') if kind == 's' else data)
        else:
            self.queue.extend(packets)
            if self.poll is not None and not self.poll.done():
                self.poll.set_result(True)

    def ws_write(self, opcode, payload):
        n = len(payload)
        if n < 126:
            head = struct.pack('!BB', 0x80 | opcode, n)
        elif n < 65536:
            head = struct.pack('!BBH', 0x80 | opcode, 126, n)
        else:
            head = struct.pack('!BBQ', 0x80 | opcode, 127, n)
        try:
            self.ws.write(head + payload)
        except Exception:
            pass

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.server.remove(self)
        if self.poll is not None and not self.poll.done():
            self.poll.set_result(True)
        if self.ws is not None:
            try:
                self.ws_write(8, b'')
                self.ws.close()
            except Exception:
                pass
        if self.task:
            self.task.cancel()

    async def heartbeat(self):
        try:
            while not self.closed:
                await asyncio.sleep(PING_INTERVAL)
                self.send([('s', '2')])
                sent = time.time()
                await asyncio.sleep(PING_TIMEOUT)
                if self.last_pong < sent:
                    self.close()
        except asyncio.CancelledError:
            pass

    # --- receiving engine packets
    def on_packets(self, packets):
        for kind, data in packets:
            if self.closed:
                return
            self.last_pong = time.time()
            try:
                if kind == 'b':
                    self.on_binary(data[1:])
                elif data[:1] == '4':
                    self.on_message(data[1:])
                elif data[:1] == '1':
                    self.close()
                elif data[:1] == '2':          # client ping
                    self.send([('s', '3' + data[1:])])
            except Exception as e:             # a bad packet closes the client
                sys.stderr.write('reflector: closing %s: %r\n' % (self.sid, e))
                self.close()

    def on_message(self, text):
        if self.pending is not None:
            raise SioError('expected binary attachment')
        p = sio_decode(text)
        if p['type'] == 0:                    # CONNECT to a namespace
            self.server.connect(self, p['nsp'])
        elif p['type'] == 1:                  # DISCONNECT
            sock = self.socks.pop(p['nsp'], None)
            if sock:
                self.server.leave(sock)
            if p['nsp'] == '/':
                self.close()
        elif p['type'] == 2:
            self.on_event(p, [])
        elif p['type'] in (5, 6):
            if p['type'] == 5:
                p['parts'] = []
                self.pending = p
            # binary acks are ignored
        elif p['type'] == 4:
            self.close()

    def on_binary(self, data):
        p = self.pending
        if p is None:
            raise SioError('unexpected binary packet')
        p['parts'].append(data)
        if len(p['parts']) == p['attachments']:
            self.pending = None
            self.on_event(p, p['parts'])

    def on_event(self, p, parts):
        sock = self.socks.get(p['nsp'])
        if sock is None:
            return
        args = p['data'] if isinstance(p['data'], list) else []
        if parts:
            args = _reconstruct(args, parts)
        if p['id'] is not None:
            # Node's reflector throws "Callbacks are not supported when
            # broadcasting" here, which drops the client.
            raise SioError('callbacks are not supported when broadcasting')
        self.server.reflect(sock, args)


class Reflector(object):
    def __init__(self, main_host=None):
        self.main_host = main_host
        self.sessions = {}
        self.spaces = {}      # (host-or-None, name) -> set of Sock

    def remove(self, session):
        self.sessions.pop(session.sid, None)
        for sock in list(session.socks.values()):
            self.leave(sock)
        session.socks.clear()

    def leave(self, sock):
        members = self.spaces.get(sock.nspkey)
        if members is not None:
            members.discard(sock)
            if not members:
                del self.spaces[sock.nspkey]

    def connect(self, session, name):
        if name in session.socks:
            return
        host = None if session.host == self.main_host else session.host
        key = (host, name)
        sock = Sock(session, key, name)
        room = session.query.get('room')
        if room:
            sock.rooms.add(room)
        self.spaces.setdefault(key, set()).add(sock)
        session.socks[name] = sock
        session.send([('s', '40' if name == '/' else '40' + name + ',')])

    def reflect(self, sender, args):
        room = next(iter(sender.rooms), None)
        packets = encode_event(sender.name, args)
        for sock in list(self.spaces.get(sender.nspkey, ())):
            if room is None or room in sock.rooms:
                sock.session.send(packets)

    # --- HTTP
    async def handle(self, reader, writer):
        try:
            await self._handle(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except Exception as e:
            sys.stderr.write('reflector: %r\n' % (e,))
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _handle(self, reader, writer):
        line = await reader.readline()
        if not line:
            return
        method, target, _ = line.decode('latin1').split(' ', 2)
        headers = {}
        while True:
            h = (await reader.readline()).decode('latin1').rstrip('\r\n')
            if not h:
                break
            k, _, v = h.partition(':')
            headers[k.strip().lower()] = v.strip()
        body = b''
        n = int(headers.get('content-length') or 0)
        if n > MAX_BODY:
            return self.respond(writer, 413, b'', 'text/plain')
        if n:
            body = await reader.readexactly(n)
        u = urlsplit(target)
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if not u.path.startswith('/socket.io'):
            return self.respond(writer, 404, b'404', 'text/plain', headers)
        if method == 'OPTIONS':
            return self.respond(writer, 200, b'', 'text/plain', headers)
        if q.get('EIO') != '3':
            return self.err(writer, 5, 'Unsupported protocol version', headers)
        transport = q.get('transport')
        sid = q.get('sid')
        upgrade = headers.get('upgrade', '').lower() == 'websocket'
        if transport not in ('polling', 'websocket'):
            return self.err(writer, 0, 'Transport unknown', headers)
        if sid is not None and sid not in self.sessions:
            return self.err(writer, 1, 'Session ID unknown', headers)
        if transport == 'websocket':
            if not upgrade:
                return self.err(writer, 3, 'Bad request', headers)
            return await self.websocket(reader, writer, headers, q, sid)
        if sid is None:
            if method != 'GET':
                return self.err(writer, 2, 'Bad handshake method', headers)
            return self.handshake(writer, headers, q)
        session = self.sessions[sid]
        if method == 'GET':
            return await self.poll(writer, headers, q, session)
        if method == 'POST':
            session.on_packets(decode_payload(body))
            return self.respond(writer, 200, b'ok', 'text/html', headers)
        self.err(writer, 3, 'Bad request', headers)

    def cors(self, headers):
        origin = headers.get('origin')
        if origin:
            return [('Access-Control-Allow-Origin', origin),
                    ('Access-Control-Allow-Credentials', 'true')]
        return [('Access-Control-Allow-Origin', '*')]

    def respond(self, writer, status, body, ctype, headers=None, extra=()):
        reason = {200: 'OK', 400: 'Bad Request', 404: 'Not Found',
                  413: 'Payload Too Large'}.get(status, '')
        head = ['HTTP/1.1 %d %s' % (status, reason),
                'Content-Type: ' + ctype,
                'Content-Length: %d' % len(body), 'Connection: close']
        for k, v in (self.cors(headers or {}) if headers is not None else []):
            head.append('%s: %s' % (k, v))
        for k, v in extra:
            head.append('%s: %s' % (k, v))
        writer.write(('\r\n'.join(head) + '\r\n\r\n').encode('latin1') + body)

    def err(self, writer, code, message, headers):
        body = json.dumps({'code': code, 'message': message}).encode()
        self.respond(writer, 400, body, 'application/json', headers)

    def open_packet(self, session, upgrades):
        return ('s', '0' + json.dumps(
            {'sid': session.sid, 'upgrades': upgrades,
             'pingInterval': int(PING_INTERVAL * 1000),
             'pingTimeout': int(PING_TIMEOUT * 1000)}, separators=(',', ':')))

    def new_session(self, headers, q, transport):
        host = headers.get('host', '')
        s = Session(self, new_sid(), host, q, transport)
        self.sessions[s.sid] = s
        s.task = asyncio.ensure_future(s.heartbeat())
        return s

    def handshake(self, writer, headers, q):
        s = self.new_session(headers, q, 'polling')
        binary = 'b64' not in q
        body = encode_payload([self.open_packet(s, ['websocket'])], binary)
        self.respond(writer, 200, body,
                     'application/octet-stream' if binary
                     else 'text/plain; charset=UTF-8', headers,
                     [('Set-Cookie', 'io=%s' % s.sid)])
        # socket.io connects the client to the default namespace at once.
        self.connect(s, '/')

    async def poll(self, writer, headers, q, session):
        if session.poll is not None and not session.poll.done():
            session.poll.set_result(True)        # supersede an older poll
        if not session.queue and not session.closed:
            fut = asyncio.get_event_loop().create_future()
            session.poll = fut
            await fut
        packets, session.queue = session.queue, []
        if session.closed and not packets:
            packets = [('s', '1')]
        binary = 'b64' not in q
        self.respond(writer, 200, encode_payload(packets, binary),
                     'application/octet-stream' if binary
                     else 'text/plain; charset=UTF-8', headers)

    # --- websocket
    async def websocket(self, reader, writer, headers, q, sid):
        key = headers.get('sec-websocket-key')
        if not key:
            return self.err(writer, 3, 'Bad request', headers)
        accept = base64.b64encode(hashlib.sha1(
            key.encode() + WS_GUID).digest()).decode()
        writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                      'Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n'
                      % accept).encode())
        if sid is None:
            s = self.new_session(headers, q, 'websocket')
            s.ws = writer
            s.send([self.open_packet(s, [])])
            self.connect(s, '/')
        else:
            s = self.sessions[sid]
            s.ws = writer          # probing: becomes active after '5'
        try:
            await self.ws_loop(reader, s)
        finally:
            if s.upgraded or sid is None:
                s.close()

    async def ws_loop(self, reader, s):
        frag = bytearray()
        fragop = None
        while not s.closed:
            b0, b1 = await reader.readexactly(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack('!H', await reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack('!Q', await reader.readexactly(8))[0]
            if n > MAX_BODY:
                return
            mask = await reader.readexactly(4) if b1 & 0x80 else None
            data = bytearray(await reader.readexactly(n))
            if mask:
                for i in range(n):
                    data[i] ^= mask[i & 3]
            if op == 8:
                return
            if op == 9:
                s.ws_write(10, bytes(data))
                continue
            if op == 10:
                continue
            if op in (1, 2):
                fragop = op
                frag = data
            elif op == 0:
                frag.extend(data)
            if not fin:
                continue
            payload = bytes(frag)
            if fragop == 1:
                text = payload.decode('utf-8', 'replace')
                if not s.upgraded and text == '2probe':
                    s.ws_write(1, b'3probe')
                    if s.poll is not None and not s.poll.done():
                        s.queue.append(('s', '6'))
                        s.poll.set_result(True)
                elif not s.upgraded and text == '5':
                    s.upgraded = True
                    s.transport = 'websocket'
                    pending, s.queue = s.queue, []
                    s.send(pending)
                elif text[:1] == 'b':
                    s.on_packets([('b', bytes([ord(text[1]) - 48]) +
                                   base64.b64decode(text[2:]))])
                else:
                    s.on_packets([('s', text)])
            else:
                s.on_packets([('b', payload)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8811)
    ap.add_argument('--bind', default='127.0.0.1')
    ap.add_argument('--main-host', default=os.environ.get('HOST'))
    a = ap.parse_args()
    server = Reflector(a.main_host)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    srv = loop.run_until_complete(
        asyncio.start_server(server.handle, a.bind, a.port))
    try:
        loop.run_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
