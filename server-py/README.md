# pencilpy: Python 3 replacement for the Pencil Code `pencils` backend

Stdlib only. `python3 -m pencilpy.server --datadir D --cachedir C --port 8816`,
or `gunicorn 'pencilpy.server:wsgi_app()'` with PENCIL_DATADIR / PENCIL_CACHEDIR.

Tests (need the Node 6.17.1 reference from ../pencilcode-harness):
    python3 tests/difftest.py --pristine DATA --node-bin NODE --ref-dir REF --work W --scenario reads|writes|fuzz|all
    python3 tests/test_path_safety.py

Spec: ../pencilcode-api-spec.md. Intended home: `server-py/` in PencilCode/pencilcode
(not pushed: do it after the Node servers are replaced; see the spec, section 5).

`tests/test_fish.py` exercises the webhook listener; `tests/socket/` compares
the reflector with the Node one (see its README).
