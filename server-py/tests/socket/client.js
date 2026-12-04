// Drives a reflector with the real socket.io-client 1.2.0 and prints, per
// client, the events it received (sorted), so two servers can be compared.
var io = require('socket.io-client');
var port = process.argv[2], mainhost = process.argv[3];
var log = {};
function mk(name, host, path, query, transports) {
  var url = 'http://' + host + ':' + port + path;
  var s = io(url, { query: query ? 'room=' + query : '', transports: transports,
                    forceNew: true, reconnection: false });
  log[name] = [];
  s.on('connect', function() { log[name].push('#connect'); });
  s.on('disconnect', function() { log[name].push('#disconnect'); });
  s.on('hello', function() { log[name].push('hello ' + JSON.stringify([].slice.call(arguments))); });
  s.on('bin', function(b) { log[name].push('bin ' + (Buffer.isBuffer(b) ? 'buffer:' + b.length + ':' + b.toString('hex').slice(0, 24) : typeof b)); });
  s.on('other', function() { log[name].push('other ' + JSON.stringify([].slice.call(arguments))); });
  return s;
}
var host = mainhost || 'localhost';
var A = mk('A-r1-poll', host, '/', 'r1', ['polling']);
var B = mk('B-r1-ws', host, '/', 'r1', ['websocket']);
var C = mk('C-r2-upg', host, '/', 'r2', ['polling', 'websocket']);
var D = mk('D-none', host, '/', null, ['polling']);
var E = mk('E-chat-localhost', 'localhost', '/chat', null, ['websocket']);
var F = mk('F-chat-127', '127.0.0.1', '/chat', null, ['websocket']);
var G = mk('G-chat2-127', '127.0.0.1', '/chat2', null, ['websocket']);
function step(t, f) { setTimeout(f, t); }
step(1500, function() {
  A.emit('hello', 1, 'two', { three: [3, null, true], u: 'é中😀' });
  D.emit('hello', 'from-D');
  E.emit('hello', 'chat-E');
  G.emit('other', 'chat2-G', 2.5, -0, 1e21);
});
step(2500, function() {
  B.emit('bin', new Buffer([1, 2, 3, 254]));
  C.emit('hello', { nested: new Buffer('hi'), n: 1 });
});
step(3500, function() { if (!process.env.ACK) return;
  A.emit('hello', 'with-ack', function() {});   // makes Node drop the client
});
step(4500, function() {
  D.emit('hello', 'after-ack');
  Object.keys(log).sort().forEach(function(k) {
    console.log(k + ': ' + JSON.stringify(log[k].sort()).slice(0, 400));
  });
  process.exit(0);
});
