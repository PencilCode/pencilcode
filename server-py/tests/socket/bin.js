var io = require('socket.io-client');
var port = process.argv[2], tr = process.argv[3];
function mk(n) { var s = io('http://localhost:' + port + '/', {transports: [tr], forceNew: true, reconnection: false});
  s.on('bin', function(b, x) { console.log(n, 'got', Buffer.isBuffer(b) ? b.length + ':' + b.slice(0, 6).toString('hex') : typeof b, JSON.stringify(x)); }); return s; }
var a = mk('a'), b = mk('b');
setTimeout(function() { var buf = Buffer.alloc ? Buffer.from([1, 2, 3, 254]) : new Buffer([1, 2, 3, 254]); a.emit('bin', buf, {k: 1}); }, 1000);
setTimeout(function() { process.exit(0); }, 2500);
