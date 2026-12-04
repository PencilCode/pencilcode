# server-py

A Python 3 implementation of the `pencils` backend (`/load`, `/save`, `/code`,
`/home`, `/run`, `/print`, `/thumb`, `/log`), using only the standard library.
It reads and writes the same data directory and returns the same responses as
`server/`.

    python3 -m pencilpy.server --datadir DATA --cachedir CACHE --port 8816

or under gunicorn / uwsgi:

    PENCIL_DATADIR=... PENCIL_CACHEDIR=... gunicorn 'pencilpy.server:wsgi_app()'

## Tests

`tests/difftest.py` starts the Node server (Node 6, Express 4.16 as pinned in
`npm-shrinkwrap.json`) and this server, each on its own copy of a data
directory, sends the same requests to both and compares status, headers,
bodies and the final file trees:

    python3 tests/difftest.py --pristine DATA --node-bin NODE --ref-dir SERVER_CHECKOUT \
        --work WORKDIR --scenario reads|writes|fuzz|all

`tests/test_path_safety.py` checks that file names and keys stay inside the
owner's directory.
