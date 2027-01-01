"""Ricevitore dei webhook dei ticket: un piccolo server a parte (non la GUI), che di default ascolta solo su 127.0.0.1.

Perche' separato: la GUI rifiuta ogni richiesta che non sia locale e con il suo token (protezione da CSRF e DNS rebinding), e deve restare cosi'.
Il ricevitore accetta solo `POST /hook/<collegamento>` con la firma (o il segreto) del collegamento, rilegge il ticket nominato (SOLO lettura) e
scrive la novita' in locale. Per farlo arrivare da Internet serve un tunnel o un reverse proxy scelto da te: aigit non apre nulla da solo.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..lang import print  # noqa: A004
from ..store import Store
from . import events
from .base import TicketError
from .connections import load_all, open_provider


def make_server(repo: Path, host: str = "127.0.0.1", port: int = 8790, connections: dict | None = None) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            u = urlparse(self.path)
            parts = [p for p in u.path.split("/") if p]
            if len(parts) != 2 or parts[0] != "hook":
                return self._send(404, {"error": "usa POST /hook/<collegamento>"})
            conns = connections if connections is not None else load_all()
            conn = conns.get(parts[1])
            if conn is None:
                return self._send(404, {"error": "collegamento sconosciuto"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send(400, {"error": "Content-Length non valido"})
            if n > events.MAX_BODY:
                return self._send(413, {"error": "corpo troppo grande"})
            body = self.rfile.read(n)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            store = Store(repo)
            try:
                try:
                    provider = open_provider(parts[1], conns)
                except TicketError as e:
                    return self._send(500, {"error": str(e)})
                code, out = events.handle(store, conn, provider, dict(self.headers.items()), body, q)
            finally:
                store.close()
            self._send(code, out)

        def do_GET(self):
            self._send(405, {"error": "solo POST"})

    return ThreadingHTTPServer((host, port), H)


def serve(repo: Path, host: str = "127.0.0.1", port: int = 8790) -> None:
    srv = make_server(repo, host, port)
    print(f"ricevitore webhook su http://{host}:{srv.server_address[1]}/hook/<collegamento>  (Ctrl+C per fermarlo)")
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("ATTENZIONE: ascolta su una rete: la firma dei collegamenti e' l'unica protezione, e il traffico non e' cifrato (metti un proxy HTTPS davanti)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def start_background(repo: Path, host: str = "127.0.0.1", port: int = 0, connections: dict | None = None):
    """Per i test: avvia il ricevitore in un thread e lo restituisce (porta in `server_address`)."""
    srv = make_server(repo, host, port, connections)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
