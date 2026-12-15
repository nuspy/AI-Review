"""Un YouTrack finto su HTTP vero (127.0.0.1): issue con campi personalizzati (State/Type/Assignee), commenti, tag, comandi, progetti.
E' la mia lettura della documentazione, non una prova contro il prodotto."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


class FakeYoutrack:
    def __init__(self, token: str = "perm:tok"):
        self.token = token
        self.issues: dict[str, dict] = {}
        self.states = ["Open", "In Progress", "Done"]
        self.projects = [{"id": "0-7", "shortName": "SHOP", "name": "Negozio"}]
        self.requests: list[tuple[str, str, object]] = []
        self.commands: list[tuple[str, str]] = []
        self.throttle = 0
        self.no_admin = False
        self.next_comment = 40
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
                if self.headers.get("Authorization") != f"Bearer {fake.token}":
                    return self._send(401, {"error": "Unauthorized", "error_description": "Invalid token"})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return self._send(429, {"error": "too many"}, {"Retry-After": "0"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    code, out = fake.route(method, unquote(u.path), q, body)
                except KeyError:
                    code, out = 404, {"error": "Not Found"}
                self._send(code, out)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def add(self, key: str, summary: str, description: str = "", state: str = "Open", typ: str = "Task", tags=()):
        self.issues[key] = {"idReadable": key, "summary": summary, "description": description, "updated": 1766000000000,
                            "reporter": {"login": "rep", "fullName": "Rep"}, "project": {"shortName": key.split("-")[0]}, "tags": [{"name": t} for t in tags],
                            "customFields": [{"name": "State", "value": {"name": state}}, {"name": "Type", "value": {"name": typ}},
                                             {"name": "Assignee", "value": {"login": "ada", "fullName": "Ada"}}],
                            "comments": [], "links": []}

    def route(self, method, p, q, body):
        if p == "/api/users/me":
            return 200, {"login": "aigit-bot", "fullName": "Aigit"}
        if p == "/api/commands" and method == "POST":
            for i in body["issues"]:
                it = self.issues[i["idReadable"]]
                self.commands.append((i["idReadable"], body["query"]))
                st = re.fullmatch(r"State (?:\{(.+)\}|(\S+))", body["query"])
                if st:
                    val = st.group(1) or st.group(2)
                    if val not in self.states:
                        return 400, {"error": "Bad Request", "error_description": f"valore sconosciuto {val}"}
                    next(f for f in it["customFields"] if f["name"] == "State")["value"] = {"name": val}
                tg = re.fullmatch(r"tag (?:\{(.+)\}|(\S+))", body["query"])
                if tg:
                    it["tags"].append({"name": tg.group(1) or tg.group(2)})
                rel = re.fullmatch(r"relates to (\S+)", body["query"])
                if rel:
                    it["links"].append({"direction": "BOTH", "linkType": {"name": "Relate", "sourceToTarget": "relates to", "targetToSource": "relates to"},
                                        "issues": [{"idReadable": rel.group(1), "summary": ""}]})
            return 200, {}
        if p == "/api/admin/projects":
            return 200, self.projects
        m = re.fullmatch(r"/api/admin/projects/(\w+)/customFields", p)
        if m:
            if self.no_admin:
                return 403, {"error": "Forbidden"}
            return 200, [{"field": {"name": "State"}, "bundle": {"values": [{"name": s, "isResolved": s == "Done"} for s in self.states]}}]
        if p == "/api/issues" and method == "GET":
            s = q.get("query", "").lower()
            return 200, [d for d in self.issues.values() if s in (d["summary"] + d["description"]).lower()][:int(q.get("$top", 50))]
        if p == "/api/issues" and method == "POST":
            if not isinstance(body, dict) or not body.get("summary") or not body.get("project", {}).get("id"):
                return 400, {"error": "Bad Request"}
            short = next(pr["shortName"] for pr in self.projects if pr["id"] == body["project"]["id"])
            n = 1 + max([int(k.split("-")[1]) for k in self.issues if k.startswith(short + "-")], default=0)
            self.add(f"{short}-{n}", body["summary"], body.get("description", ""))
            return 200, {"idReadable": f"{short}-{n}"}
        m = re.fullmatch(r"/api/issues/([\w-]+)(?:/comments(?:/([\w-]+))?)?", p)
        if m:
            it = self.issues[m.group(1)]
            if p.endswith("/comments") and method == "POST":
                self.next_comment += 1
                it["comments"].append({"id": f"4-{self.next_comment}", "text": body["text"], "created": 1766000001000, "author": {"login": "aigit-bot"}})
                return 200, {"id": f"4-{self.next_comment}"}
            if m.group(2) and method == "POST":
                for c in it["comments"]:
                    if c["id"] == m.group(2):
                        c["text"] = body["text"]
                        return 200, {"id": c["id"]}
                return 404, {"error": "Not Found"}
            if method == "GET":
                return 200, it
        return 404, {"error": "Not Found"}
