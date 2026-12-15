"""La GUI sotto richieste parallele, come le fa il browser: con un server vero (uvicorn), non con il client di prova seriale.
Difetto trovato dalla prova di accettazione: meta' delle richieste rispondevano 500 («SQLite objects created in a thread…»)."""
import concurrent.futures as cf
import re
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn

from aigit.gui.server import create_app
from test_fixes import proj  # noqa: F401  (fixture)


@pytest.fixture
def server(proj):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = uvicorn.Server(uvicorn.Config(create_app(proj, token="tok"), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield port
    srv.should_exit = True
    t.join(timeout=10)


def test_parallel_requests_never_fail_with_a_thread_error(server):
    def get(path):
        rq = urllib.request.Request(f"http://127.0.0.1:{server}{path}", headers={"X-Aigit-Token": "tok"})
        try:
            return urllib.request.urlopen(rq, timeout=30).status
        except Exception as e:  # noqa: BLE001
            return getattr(e, "code", repr(e))
    paths = ["/api/state", "/api/tests", "/api/tickets", "/api/settings", "/api/spec", "/api/deps"] * 12
    with cf.ThreadPoolExecutor(16) as ex:
        res = list(ex.map(get, paths))
    assert set(res) == {200}, {r: res.count(r) for r in set(res)}
