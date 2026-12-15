"""Un server SMTP finto su socket vero (127.0.0.1): EHLO, AUTH PLAIN, MAIL/RCPT/DATA. Conserva i messaggi ricevuti.
Prova che aigit parla SMTP e non manda nulla senza approvazione; non e' un server di posta."""
from __future__ import annotations

import base64
import socketserver
import threading


class FakeSmtp:
    def __init__(self, user: str = "bot", password: str = "pw", reject: tuple[str, ...] = ()):
        self.user, self.password, self.reject = user, password, reject
        self.messages: list[dict] = []
        self.auth_failures = 0
        self.connections = 0
        fake = self

        class H(socketserver.StreamRequestHandler):
            def send(self, line: str):
                self.wfile.write((line + "\r\n").encode("utf-8"))
                self.wfile.flush()

            def handle(self):
                fake.connections += 1
                self.send("220 fake ESMTP")
                sender, rcpts, authed = "", [], False
                while True:
                    raw = self.rfile.readline()
                    if not raw:
                        return
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    cmd = line.split(" ", 1)[0].upper()
                    if cmd in ("EHLO", "HELO"):
                        self.wfile.write(b"250-fake\r\n250 AUTH PLAIN\r\n")
                        self.wfile.flush()
                    elif cmd == "AUTH":
                        parts = line.split(" ")
                        cred = base64.b64decode(parts[2]).decode("utf-8").split("\0") if len(parts) > 2 else []
                        if cred[1:] == [fake.user, fake.password]:
                            authed = True
                            self.send("235 ok")
                        else:
                            fake.auth_failures += 1
                            self.send("535 5.7.8 credenziali errate")
                    elif cmd == "MAIL":
                        sender, rcpts = line.split(":", 1)[1].strip(" <>"), []
                        self.send("250 ok" if authed or not fake.user else "530 serve l'autenticazione")
                    elif cmd == "RCPT":
                        addr = line.split(":", 1)[1].strip(" <>")
                        if addr in fake.reject:
                            self.send("550 utente sconosciuto")
                        else:
                            rcpts.append(addr)
                            self.send("250 ok")
                    elif cmd == "DATA":
                        self.send("354 end with .")
                        lines = []
                        while True:
                            l = self.rfile.readline().decode("utf-8", "replace").rstrip("\r\n")
                            if l == ".":
                                break
                            lines.append(l[1:] if l.startswith("..") else l)
                        raw_msg = "\n".join(lines)
                        head, _, body = raw_msg.partition("\n\n")
                        fake.messages.append({"from": sender, "to": rcpts, "headers": head, "body": body})
                        self.send("250 queued")
                    elif cmd == "NOOP":
                        self.send("250 ok")
                    elif cmd == "QUIT":
                        self.send("221 bye")
                        return
                    else:
                        self.send("502 non implementato")

        class S(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.srv = S(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
