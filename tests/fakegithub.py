"""Un piccolo GitHub finto su HTTP vero (127.0.0.1): issue, commenti, etichette, ricerca, stato aperto/chiuso, pull request tra le issue
e limite di richieste. Rifiuta cio' che GitHub rifiuterebbe (token, repository sbagliato, corpo non valido).
Non e' GitHub: e' la mia lettura della documentazione, non una prova contro il prodotto."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class FakeGithub:
    def __init__(self, repo: str = "acme/shop", token: str = "ghp_tok"):
        self.repo, self.token = repo, token
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self.throttle = 0
        self.next_comment = 500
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
                    return self._send(401, {"message": "Bad credentials"})
                if self.headers.get("Accept") != "application/vnd.github+json":
                    return self._send(415, {"message": "wrong Accept"})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return self._send(403, {"message": "API rate limit exceeded"}, {"Retry-After": "0", "X-RateLimit-Remaining": "0"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                try:
                    code, out = fake.route(method, u.path, q, body)
                except KeyError:
                    code, out = 404, {"message": "Not Found"}
                self._send(code, out)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PATCH(self):
                self._handle("PATCH")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def add(self, number: int, title: str, body: str = "", state: str = "open", labels=(), pull_request: bool = False):
        d = {"number": number, "title": title, "body": body, "state": state, "labels": [{"name": l} for l in labels], "user": {"login": "reporter"},
             "assignee": None, "html_url": f"https://github.com/{self.repo}/issues/{number}", "updated_at": "2026-12-01T10:00:00Z", "comments": 0}
        if pull_request:
            d["pull_request"] = {"url": "x"}
        self.issues[number] = d
        self.comments[number] = []
        return d

    def _render(self, n):
        d = dict(self.issues[n])
        d["comments"] = len(self.comments[n])
        return d

    def route(self, method, p, q, body):
        if p == "/user":
            return 200, {"login": "aigit-bot"}
        pre = f"/repos/{self.repo}"
        if p == pre:
            return 200, {"full_name": self.repo}
        if p == "/search/issues":
            if f"repo:{self.repo}" not in q.get("q", ""):
                return 422, {"message": "Validation Failed"}
            words = [w for w in q["q"].split() if ":" not in w]
            hits = [self._render(n) for n, d in self.issues.items() if not d.get("pull_request") and all(w.lower() in (d["title"] + d["body"]).lower() for w in words)]
            return 200, {"total_count": len(hits), "items": hits[:int(q.get("per_page", 30))]}
        if not p.startswith(pre + "/issues"):
            return 404, {"message": "Not Found"}
        rest = p[len(pre + "/issues"):]
        if rest == "" and method == "POST":
            if not isinstance(body, dict) or not str(body.get("title", "")).strip():
                return 422, {"message": "Validation Failed", "errors": [{"field": "title", "code": "missing_field"}]}
            n = max(self.issues, default=0) + 1
            self.add(n, body["title"], body.get("body", ""), labels=body.get("labels", []))
            return 201, self._render(n)
        if rest.startswith("/comments/") and method == "PATCH":
            cid = int(rest.split("/")[2])
            for lst in self.comments.values():
                for c in lst:
                    if c["id"] == cid:
                        c["body"] = body["body"]
                        return 200, c
            return 404, {"message": "Not Found"}
        parts = rest.strip("/").split("/")
        n = int(parts[0])
        if n not in self.issues:
            return 404, {"message": "Not Found"}
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "" and method == "GET":
            return 200, self._render(n)
        if sub == "" and method == "PATCH":
            if body.get("state") not in ("open", "closed"):
                return 422, {"message": "Validation Failed"}
            self.issues[n]["state"] = body["state"]
            return 200, self._render(n)
        if sub == "comments" and method == "GET":
            return 200, self.comments[n]
        if sub == "comments" and method == "POST":
            if not isinstance(body, dict) or not isinstance(body.get("body"), str) or not body["body"].strip():
                return 422, {"message": "Validation Failed"}
            self.next_comment += 1
            c = {"id": self.next_comment, "user": {"login": "aigit-bot"}, "created_at": "2026-12-02T10:00:00Z", "body": body["body"]}
            self.comments[n].append(c)
            return 201, c
        if sub == "labels" and method == "POST":
            have = {l["name"] for l in self.issues[n]["labels"]}
            self.issues[n]["labels"] += [{"name": l} for l in body["labels"] if l not in have]
            return 200, self.issues[n]["labels"]
        return 404, {"message": "Not Found"}
