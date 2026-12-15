"""Un piccolo GitLab finto su HTTP vero (127.0.0.1, API v4): progetto per percorso o id, issue per `iid`, note (anche di sistema), etichette, link tra issue,
stato opened/closed e limite di richieste (429). Non e' GitLab: e' la mia lettura della documentazione, non una prova contro il prodotto."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


class FakeGitlab:
    def __init__(self, path: str = "acme/shop", pid: int = 77, token: str = "glpat-tok"):
        self.path_ns, self.pid, self.token = path, pid, token
        self.issues: dict[int, dict] = {}
        self.notes: dict[int, list[dict]] = {}
        self.links: list[tuple[int, int]] = []
        self.requests: list[tuple[str, str, dict | None]] = []
        self.throttle = 0
        self.next_note = 900
        self.no_links = False
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None, headers=None):
                data = b"" if obj is None else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                fake.requests.append((method, u.path, body))
                if self.headers.get("PRIVATE-TOKEN") != fake.token:
                    return self._send(401, {"message": "401 Unauthorized"})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return self._send(429, {"message": "Retry later"}, {"Retry-After": "0"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    code, out = fake.route(method, unquote(urlparse(self.path).path), q, body)
                except KeyError:
                    code, out = 404, {"message": "404 Not found"}
                self._send(code, out)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/api/v4"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def add(self, iid: int, title: str, description: str = "", state: str = "opened", labels=()):
        self.issues[iid] = {"iid": iid, "title": title, "description": description, "state": state, "labels": list(labels), "author": {"username": "reporter"},
                            "assignee": None, "web_url": f"https://gitlab.example/{self.path_ns}/-/issues/{iid}", "updated_at": "2026-12-01T10:00:00Z", "issue_type": "issue"}
        self.notes[iid] = []

    def _render(self, iid):
        d = dict(self.issues[iid])
        d["user_notes_count"] = len([n for n in self.notes[iid] if not n["system"]])
        return d

    def route(self, method, p, q, body):
        if p == "/api/v4/user":
            return 200, {"username": "aigit-bot"}
        pre = "/api/v4/projects/"
        if not p.startswith(pre):
            return 404, {"message": "404 Not found"}
        rest = p[len(pre):]
        proj, _, tail = rest.partition("/issues")
        if proj not in (self.path_ns, str(self.pid)):
            return 404, {"message": "404 Project Not Found"}
        if tail == "" and proj == rest:
            return 200, {"id": self.pid, "path_with_namespace": self.path_ns}
        if rest in (self.path_ns, str(self.pid)):
            return 200, {"id": self.pid, "path_with_namespace": self.path_ns}
        if tail == "" and method == "GET":
            s = q.get("search", "").lower()
            return 200, [self._render(i) for i, d in self.issues.items() if s in (d["title"] + d["description"]).lower()][:int(q.get("per_page", 20))]
        if tail == "" and method == "POST":
            if not isinstance(body, dict) or not str(body.get("title", "")).strip():
                return 400, {"message": {"title": ["can't be blank"]}}
            iid = max(self.issues, default=0) + 1
            self.add(iid, body["title"], body.get("description", ""), labels=[l for l in str(body.get("labels", "")).split(",") if l])
            return 201, self._render(iid)
        parts = tail.strip("/").split("/")
        iid = int(parts[0])
        if iid not in self.issues:
            return 404, {"message": "404 Not found"}
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "" and method == "GET":
            return 200, self._render(iid)
        if sub == "" and method == "PUT":
            ev = body.get("state_event")
            if ev in ("close", "reopen"):
                self.issues[iid]["state"] = "closed" if ev == "close" else "opened"
            if body.get("add_labels"):
                for l in str(body["add_labels"]).split(","):
                    if l not in self.issues[iid]["labels"]:
                        self.issues[iid]["labels"].append(l)
            return 200, self._render(iid)
        if sub == "notes" and method == "GET":
            return 200, self.notes[iid]
        if sub == "notes" and method == "POST":
            if not isinstance(body, dict) or not str(body.get("body", "")).strip():
                return 400, {"message": {"body": ["can't be blank"]}}
            self.next_note += 1
            n = {"id": self.next_note, "body": body["body"], "author": {"username": "aigit-bot"}, "created_at": "2026-12-02T10:00:00Z", "system": False}
            self.notes[iid].append(n)
            return 201, n
        if sub == "notes" and method == "PUT":
            nid = int(parts[2])
            for n in self.notes[iid]:
                if n["id"] == nid:
                    n["body"] = body["body"]
                    return 200, n
            return 404, {"message": "404 Not found"}
        if sub == "links" and method == "POST":
            if self.no_links:
                return 403, {"message": "403 Forbidden"}
            self.links.append((iid, int(body["target_issue_iid"])))
            return 201, {"source_issue": {"iid": iid}, "target_issue": {"iid": body["target_issue_iid"]}}
        return 404, {"message": "404 Not found"}
