"""Un Azure DevOps finto su HTTP vero (127.0.0.1): work item con campi, commenti HTML, stati per tipo, WIQL, relazioni, PAT in Basic.
E' la mia lettura della documentazione, non una prova contro il prodotto."""
from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


class FakeAzure:
    def __init__(self, project: str = "Shop", pat: str = "pat-tok"):
        self.project, self.pat = project, pat
        self.items: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.states = {"Task": ["To Do", "Doing", "Done"], "Bug": ["New", "Active", "Closed"]}
        self.requests: list[tuple[str, str, object]] = []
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
                good = "Basic " + base64.b64encode(f":{fake.pat}".encode()).decode()
                if self.headers.get("Authorization") != good:
                    return self._send(401, {"message": "TF400813: not authorized"})
                if fake.throttle > 0:
                    fake.throttle -= 1
                    return self._send(429, {"message": "slow down"}, {"Retry-After": "0"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if "api-version" not in q:
                    return self._send(400, {"message": "api-version mancante"})
                try:
                    code, out = fake.route(method, unquote(u.path), q, body)
                except KeyError:
                    code, out = 404, {"message": "TF401232: work item does not exist"}
                self._send(code, out)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PATCH(self):
                self._handle("PATCH")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/acme"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def add(self, id_: int, title: str, description: str = "", state: str = "To Do", typ: str = "Task", ac: str = "", tags: str = ""):
        self.items[id_] = {"id": id_, "rev": 1, "fields": {
            "System.Title": title, "System.Description": description, "System.State": state, "System.WorkItemType": typ,
            "System.AssignedTo": {"displayName": "Ada", "uniqueName": "ada@x"}, "System.CreatedBy": {"displayName": "Rep"},
            "System.Tags": tags, "System.ChangedDate": "2026-12-01T10:00:00Z", "Microsoft.VSTS.Common.AcceptanceCriteria": ac},
            "relations": [], "_links": {"html": {"href": f"https://dev.azure.com/acme/{self.project}/_workitems/edit/{id_}"}}}
        self.comments[id_] = []

    def _apply(self, it, ops):
        for op in ops:
            path = op["path"]
            if path.startswith("/fields/"):
                if path.endswith("System.State") and op["value"] not in self.states[it["fields"]["System.WorkItemType"]]:
                    raise ValueError("TF401347: stato non valido")
                it["fields"][path[len("/fields/"):]] = op["value"]
            elif path == "/relations/-":
                it["relations"].append({"rel": op["value"]["rel"], "url": op["value"]["url"], "attributes": {}})

    def route(self, method, p, q, body):
        if p == "/acme/_apis/connectionData":
            return 200, {"authenticatedUser": {"providerDisplayName": "aigit-bot"}}
        if p == f"/acme/_apis/projects/{self.project}":
            return 200, {"name": self.project}
        if p == "/acme/_apis/wit/workitemsbatch":
            return 200, {"value": [self.items[i] for i in body["ids"]]}
        pre = f"/acme/{self.project}/_apis/wit/"
        if not p.startswith(pre):
            return 404, {"message": "progetto inesistente"}
        rest = p[len(pre):]
        if rest == "wiql":
            term = re.search(r"CONTAINS '(.*?)'", body["query"])
            t = term.group(1).replace("''", "'").lower() if term else ""
            return 200, {"workItems": [{"id": i} for i, d in self.items.items() if t in d["fields"]["System.Title"].lower()]}
        m = re.fullmatch(r"workitemtypes/([^/]+)/states", rest)
        if m:
            return 200, {"value": [{"name": s} for s in self.states[m.group(1)]]}
        m = re.fullmatch(r"workitems/\$(\w+)", rest)
        if m and method == "POST":
            ops = {o["path"]: o["value"] for o in body}
            nid = max(self.items, default=0) + 1
            self.add(nid, ops["/fields/System.Title"], ops.get("/fields/System.Description", ""), typ=m.group(1), tags=ops.get("/fields/System.Tags", ""),
                     state=self.states[m.group(1)][0])
            return 200, self.items[nid]
        m = re.fullmatch(r"workitems/(\d+)", rest, re.I)
        if m:
            it = self.items[int(m.group(1))]
            if method == "GET":
                want = q.get("fields")
                if want:
                    return 200, {**it, "fields": {k: v for k, v in it["fields"].items() if k in want.split(",")}}
                return 200, it
            if method == "PATCH":
                try:
                    self._apply(it, body)
                except ValueError as e:
                    return 400, {"message": str(e)}
                return 200, it
        m = re.fullmatch(r"workitems/(\d+)/comments(?:/(\d+))?", rest, re.I)
        if m:
            wid = int(m.group(1))
            if wid not in self.items:
                raise KeyError(wid)
            if m.group(2) is None and method == "GET":
                return 200, {"comments": self.comments[wid]}
            if m.group(2) is None and method == "POST":
                self.next_comment += 1
                c = {"id": self.next_comment, "text": body["text"], "createdBy": {"displayName": "aigit-bot"}, "createdDate": "2026-12-02T10:00:00Z"}
                self.comments[wid].append(c)
                return 200, c
            if method == "PATCH":
                for c in self.comments[wid]:
                    if c["id"] == int(m.group(2)):
                        c["text"] = body["text"]
                        return 200, c
                return 404, {"message": "commento inesistente"}
        return 404, {"message": "non trovato"}
