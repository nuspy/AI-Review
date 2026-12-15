"""Un Linear finto su HTTP vero (127.0.0.1): risponde alle operazioni GraphQL che usa aigit, riconosciute dal nome dell'operazione.
NON valida la sintassi GraphQL (lo fa un test con graphql-core) ne' lo schema reale di Linear: e' la mia lettura della documentazione."""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeLinear:
    def __init__(self, key: str = "lin_api_tok"):
        self.key = key
        self.team = {"id": "team-1", "key": "ENG"}
        self.states = [{"id": "s-todo", "name": "Todo", "type": "unstarted"}, {"id": "s-prog", "name": "In Progress", "type": "started"},
                       {"id": "s-rev", "name": "In Review", "type": "started"}, {"id": "s-done", "name": "Done", "type": "completed"}]
        self.labels = {"aigit-ok": "l-1", "debito": "l-2"}
        self.issues: dict[str, dict] = {}
        self.relations: list[tuple[str, str]] = []
        self.requests: list[tuple[str, dict]] = []
        self.throttle = 0
        self.auth_seen: list[str] = []
        self.next_comment = 0
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                fake.auth_seen.append(self.headers.get("Authorization", ""))
                fake.requests.append((body["query"].split("{")[0].strip(), body.get("variables") or {}))

                def send(code, obj, headers=None):
                    data = json.dumps(obj).encode()
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    for k, v in (headers or {}).items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(data)
                if self.headers.get("Authorization") != fake.key:
                    return send(400, {"errors": [{"message": "Authentication required, not authenticated", "extensions": {"type": "authentication error"}}]})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return send(429, {"errors": [{"message": "Rate limited"}]}, {"Retry-After": "0"})
                op = re.match(r"\s*(?:query|mutation)\s+(\w+)", body["query"])
                try:
                    send(200, {"data": fake.run(op.group(1) if op else "", body.get("variables") or {})})
                except KeyError as e:
                    send(200, {"errors": [{"message": f"Entity not found: {e}"}]})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/graphql"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def add(self, ident: str, title: str, description: str = "", state: str = "Todo", labels=()):
        st = next(s for s in self.states if s["name"] == state)
        self.issues[ident] = {"id": "id-" + ident, "identifier": ident, "title": title, "description": description, "url": f"https://linear.app/x/issue/{ident}",
                              "updatedAt": "2026-12-01T10:00:00Z", "state": st, "team": self.team, "assignee": None, "creator": {"name": "Ada"},
                              "labels": {"nodes": [{"name": l} for l in labels]}, "children": {"nodes": []}, "comments": {"nodes": []}}

    def _by_id(self, i):
        return next(v for v in self.issues.values() if v["id"] == i)

    def run(self, op, v):
        if op == "Viewer":
            return {"viewer": {"name": "aigit bot", "email": "bot@x"}}
        if op == "IssueByKey":
            return {"issue": self.issues.get(v["id"])}
        if op == "Search":
            return {"searchIssues": {"nodes": [i for i in self.issues.values() if v["term"].lower() in (i["title"] + i["description"]).lower()][:v["first"]]}}
        if op == "States":
            return {"team": {"states": {"nodes": self.states}}}
        if op == "Labels":
            return {"issueLabels": {"nodes": [{"id": self.labels[n], "name": n} for n in v["names"] if n in self.labels]}}
        if op == "Team":
            return {"teams": {"nodes": [self.team] if v["key"] == self.team["key"] else []}}
        if op == "AddComment":
            i = self._by_id(v["issue"])
            self.next_comment += 1
            c = {"id": f"c-{self.next_comment}", "body": v["body"], "createdAt": "2026-12-02T10:00:00Z", "user": {"name": "aigit bot"}}
            i["comments"]["nodes"].append(c)
            return {"commentCreate": {"success": True, "comment": {"id": c["id"]}}}
        if op == "EditComment":
            for i in self.issues.values():
                for c in i["comments"]["nodes"]:
                    if c["id"] == v["id"]:
                        c["body"] = v["body"]
                        return {"commentUpdate": {"success": True}}
            return {"commentUpdate": {"success": False}}
        if op == "SetState":
            self._by_id(v["id"])["state"] = next(s for s in self.states if s["id"] == v["state"])
            return {"issueUpdate": {"success": True}}
        if op == "AddLabel":
            name = next(n for n, i in self.labels.items() if i == v["label"])
            i = self._by_id(v["id"])
            if name not in [l["name"] for l in i["labels"]["nodes"]]:
                i["labels"]["nodes"].append({"name": name})
            return {"issueAddLabel": {"success": True}}
        if op == "Create":
            ident = f"ENG-{len(self.issues) + 1}"
            names = [n for n, i in self.labels.items() if i in (v.get("labels") or [])]
            self.add(ident, v["title"], v["desc"], labels=names)
            return {"issueCreate": {"success": True, "issue": {"identifier": ident}}}
        if op == "Relate":
            self.relations.append((self._by_id(v["issue"])["identifier"], self._by_id(v["other"])["identifier"]))
            return {"issueRelationCreate": {"success": True}}
        raise KeyError(op)
