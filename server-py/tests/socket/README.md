# Reflector comparison

`client.js` and `bin.js` drive a reflector with the real socket.io-client 1.2.0
(polling, websocket and upgrading clients, rooms, namespaces on two hosts,
binary arguments, unicode) and print what each client received.  Run them
against the Node reflector (`server/socket.js` with `HOST=localhost:PORT`)
and against `python3 -m pencilpy.reflector --port P --main-host localhost:P`
and diff the output:

    node client.js PORT localhost
    node bin.js PORT polling      # or websocket

Needs `socket.io-client@1.2.0` (run with Node 6).  Setting `ACK=1` makes one
client emit with an acknowledgement callback; the Node reflector crashes on
that, the Python reflector only drops the client.
