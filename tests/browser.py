"""Un browser vero senza finestra, guidato dal suo protocollo (CDP): per provare la pagina premendone i bottoni. Nessuna libreria in piu'."""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request

PLACES = (os.environ.get("AIGIT_TEST_BROWSER", ""), r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", *(shutil.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")))
RECORD = """window.__calls = [];
const real = window.fetch;
window.fetch = (url, o = {}) => { window.__calls.push({ method: o.method || "GET", url: String(url), body: o.body ? JSON.parse(o.body) : null }); return real(url, o); };"""


def found() -> str:
    return next((p for p in PLACES if p and os.path.exists(p)), "")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Ws:
    """Il minimo di WebSocket che serve: messaggi di testo, anche a pezzi."""

    def __init__(self, url: str):
        host, path = url[len("ws://"):].split("/", 1)
        name, port = host.split(":")
        self.sock = socket.create_connection((name, int(port)), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.file = self.sock.makefile("rb")
        assert b"101" in self.file.readline()
        while self.file.readline().strip():
            pass

    def send(self, text: str) -> None:
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else bytes([0xFF]) + struct.pack(">Q", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        whole = b""
        while True:
            a, b = self.file.read(2)
            n = b & 0x7F
            if n > 125:
                n = struct.unpack(">H", self.file.read(2))[0] if n == 126 else struct.unpack(">Q", self.file.read(8))[0]
            data = self.file.read(n)
            if a & 0x0F < 3:                                                # ping e pong non sono messaggi
                whole += data
                if a & 0x80:
                    return whole.decode()


class Browser:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="aigit-browser-")
        port = free_port()
        self.proc = subprocess.Popen([found(), "--headless=new", "--disable-gpu", "--no-first-run", "--lang=it-IT", f"--remote-debugging-port={port}", f"--user-data-dir={self.dir}",
                                      *(["--no-sandbox"] if os.environ.get("CI") else []), "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pages, end = [], time.time() + 60
        while not pages:
            try:
                pages = [t for t in json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2).read()) if t["type"] == "page"]
            except OSError:
                if time.time() > end:
                    self.close()
                    raise
                time.sleep(0.2)
        self.ws, self.n, self.errors = _Ws(pages[0]["webSocketDebuggerUrl"]), 0, []
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Page.addScriptToEvaluateOnNewDocument", source=RECORD)

    def send(self, method: str, **params) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("method") == "Runtime.exceptionThrown":
                d = m["params"]["exceptionDetails"]
                self.errors.append((d.get("exception") or {}).get("description") or d.get("text"))
            if m.get("method") == "Runtime.consoleAPICalled" and m["params"]["type"] == "error":
                self.errors.append(" ".join(str(a.get("value") or a.get("description")) for a in m["params"]["args"])[:400])
            if m.get("id") == self.n:
                assert "error" not in m, m
                return m["result"]

    def js(self, code: str):
        r = self.send("Runtime.evaluate", expression=f"(() => {{ {code} }})()", returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in r, r
        return r["result"].get("value")

    def size(self, width: int, height: int) -> None:
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 600)

    def open(self, url: str) -> None:
        self.send("Page.navigate", url="about:blank")                      # solo il # cambiato non ricaricherebbe la pagina
        self.send("Page.navigate", url=url)
        self.see("main h1, main .banner, main p", css=True)

    def see(self, what: str, css: bool = False, most: float = 60) -> None:
        """Aspetta che la pagina mostri un testo (o un elemento)."""
        end = time.time() + most
        test = f"return !!document.querySelector({json.dumps(what)})" if css else f"return document.body.innerText.includes({json.dumps(what)})"
        while not self.js(test):
            assert time.time() < end, f"mai visto «{what}». La pagina dice: {self.js('return document.body.innerText')[:1500]} {self.errors[-3:]}"
            time.sleep(0.1)

    def press(self, label: str) -> None:
        """Preme, con il mouse, il primo bottone, collegamento o casella che si vede con quel testo."""
        find = f"""const e = [...document.querySelectorAll("button, a, label, summary")].find((x) => x.innerText.includes({json.dumps(label)}) && x.offsetParent && !x.disabled);
            if (!e) return null; e.scrollIntoView({{ block: "center" }}); const r = e.getBoundingClientRect(); return [r.x + Math.min(r.width / 2, 40), r.y + r.height / 2];"""
        end, at = time.time() + 30, None
        while not at:
            at = self.js(find)
            assert at or time.time() < end, f"nessun bottone «{label}». La pagina dice: {self.js('return document.body.innerText')[:1500]}"
            time.sleep(0.05)
        for kind in ("mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent", type=kind, x=at[0], y=at[1], button="left", clickCount=1)

    def write(self, css: str, text: str) -> None:
        self.js(f"const e = document.querySelector({json.dumps(css)}); e.focus(); if (e.select) e.select();")
        self.send("Input.insertText", text=text)

    def calls(self, method: str, path: str) -> list:
        """Cosa ha chiesto la pagina al programma."""
        return [c["body"] for c in self.js("return window.__calls") if c["method"] == method and path in c["url"]]

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)
