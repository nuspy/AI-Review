"""Un piccolo Jira finto su HTTP vero (127.0.0.1), con le differenze che contano tra Cloud (v3) e Data Center (v2):
Cloud vuole documenti ADF e ricerca `search/jql` con token di pagina; Data Center vuole testo semplice e `search` con startAt.
Rifiuta (400/401/410) quello che il vero Jira rifiuterebbe, cosi' i test scoprono un client sbagliato.
Non e' Jira: e' la mia lettura della documentazione, non una prova contro il prodotto."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def adf(text: str) -> dict:
    return {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


class FakeJira:
    def __init__(self, variant: str, auth_header: str):
        self.variant, self.auth_header = variant, auth_header
        self.v = "3" if variant == "cloud" else "2"
        self.issues: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self.throttle = 0                      # quante prime richieste rispondere 429
        self.next_comment = 100
        self.workflow = {"To Do": [("11", "Start", "In Progress")], "In Progress": [("21", "Send to review", "In Review")],
                         "In Review": [("31", "Approve", "Done"), ("32", "Reject", "In Progress")], "Done": []}
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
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
                if self.headers.get("Authorization") != fake.auth_header:
                    return self._send(401, {"errorMessages": ["bad credentials"]})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return self._send(429, {"errorMessages": ["rate limited"]}, {"Retry-After": "0"})
                p = u.path
                pre = f"/rest/api/{fake.v}"
                if not p.startswith(pre):
                    return self._send(404, {"errorMessages": ["no such API version"]})
                p = p[len(pre):]
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    code, out = fake.route(method, p, q, body)
                except KeyError as e:
                    code, out = 404, {"errorMessages": [f"Issue Does Not Exist: {e}"]}
                self._send(code, out)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # --- dati ----------------------------------------------------------------
    def add(self, key, summary, description="", status="To Do", **extra):
        self.issues[key] = {"summary": summary, "description": description, "status": status, "comments": [],
                            "labels": [], "extra": extra}

    def _text(self, v):
        return adf(v) if (self.variant == "cloud" and isinstance(v, str)) else v

    def _render(self, key):
        i = self.issues[key]
        f = {"summary": i["summary"], "description": self._text(i["description"]) if i["description"] else None,
             "status": {"name": i["status"]}, "issuetype": {"name": "Story"}, "assignee": {"displayName": "Ada"},
             "reporter": {"displayName": "Bob"}, "labels": i["labels"], "updated": "2026-12-14T10:00:00.000+0000",
             "subtasks": [{"key": f"{key}-s", "fields": {"summary": "sotto-task", "status": {"name": "To Do"}}}],
             "issuelinks": [], "attachment": [{"filename": "a.png", "mimeType": "image/png", "size": 10}],
             "comment": {"comments": [{"id": c["id"], "author": {"displayName": "Carl"}, "created": "2026-12-14",
                                       "body": self._text(c["body"]) if isinstance(c["body"], str) else c["body"]}
                                      for c in i["comments"]]}}
        for k, v in i["extra"].items():
            f[k] = self._text(v)
        return {"key": key, "fields": f}

    def _body_ok(self, v) -> bool:
        return isinstance(v, dict) and v.get("type") == "doc" if self.variant == "cloud" else isinstance(v, str)

    def route(self, method, p, q, body):
        if p == "/myself":
            return 200, {"displayName": "aigit bot", "name": "aigit"}
        if p == "/search/jql":
            if self.variant != "cloud" or method != "POST":
                return 404, {"errorMessages": ["not found"]}
            keys = sorted(self.issues)
            start = int(body.get("nextPageToken") or 0)
            size = int(body["maxResults"])
            chunk = keys[start:start + size]
            out = {"issues": [self._render(k) for k in chunk]}
            if start + size < len(keys):
                out["nextPageToken"] = str(start + size)
            return 200, out
        if p == "/search":
            if self.variant == "cloud":
                return 410, {"errorMessages": ["The requested API has been removed. Please migrate to /rest/api/3/search/jql"]}
            keys = sorted(self.issues)
            s, size = int(body["startAt"]), int(body["maxResults"])
            return 200, {"issues": [self._render(k) for k in keys[s:s + size]], "total": len(keys), "startAt": s}
        if p == "/issueLink":
            return 201, None
        if p == "/issue" and method == "POST":
            fields = body["fields"]
            if not self._body_ok(fields.get("description")):
                return 400, {"errors": {"description": "Operation value must be " + ("an Atlassian Document" if self.variant == "cloud" else "a string")}}
            key = f"{fields['project']['key']}-{200 + len(self.issues)}"
            self.add(key, fields["summary"], "", "To Do")
            self.issues[key]["labels"] = fields.get("labels", [])
            return 201, {"key": key}
        parts = p.strip("/").split("/")                      # issue/KEY[/comment[/ID]|/transitions]
        if parts[0] != "issue" or len(parts) < 2:
            return 404, {"errorMessages": ["not found"]}
        key = parts[1]
        i = self.issues[key]
        if len(parts) == 2:
            if method == "GET":
                return 200, self._render(key)
            for op in (body or {}).get("update", {}).get("labels", []):
                if "add" in op and op["add"] not in i["labels"]:
                    i["labels"].append(op["add"])
            return 204, None
        if parts[2] == "transitions":
            if method == "GET":
                return 200, {"transitions": [{"id": t, "name": n, "to": {"name": to}} for t, n, to in self.workflow[i["status"]]]}
            tid = body["transition"]["id"]
            for t, _, to in self.workflow[i["status"]]:
                if t == tid:
                    i["status"] = to
                    return 204, None
            return 400, {"errorMessages": [f"Transition {tid} is not valid"]}
        if parts[2] == "comment":
            if not self._body_ok(body.get("body")):
                return 400, {"errors": {"comment": "Comment body is not valid for API v" + self.v}}
            if method == "POST":
                self.next_comment += 1
                i["comments"].append({"id": str(self.next_comment), "body": body["body"]})
                return 201, {"id": str(self.next_comment)}
            for c in i["comments"]:
                if c["id"] == parts[3]:
                    c["body"] = body["body"]
                    return 200, {"id": c["id"]}
            return 404, {"errorMessages": ["Can't find comment"]}
        return 404, {"errorMessages": ["not found"]}
