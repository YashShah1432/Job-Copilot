"""A small mail server on this computer that speaks IMAP, for the parts that Gmail would do."""

import imaplib
import re
import socketserver
import threading
from typing import Any


class MailServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Session)
        self.mails: list[bytes] = []
        self.spam: list[bytes] = []
        self.commands: list[str] = []
        self.searches: list[str] = []
        self.drafts: list[bytes] = []
        self.arrived = "28-Dec-2026 10:00:00 +0530"
        self.password = "secret"  # noqa: S105 - made up
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def client(self) -> type[imaplib.IMAP4]:
        """Takes the place of the encrypted connection to Gmail."""
        port = self.server_address[1]

        class Local(imaplib.IMAP4):
            def __init__(self, *_: object, timeout: float | None = None) -> None:
                super().__init__("127.0.0.1", port, timeout)

        return Local


class _Session(socketserver.StreamRequestHandler):
    server: MailServer

    def handle(self) -> None:
        self._send("* OK ready")
        while line := self.rfile.readline().decode().rstrip("\r\n"):
            tag, _, command = line.partition(" ")
            self.server.commands.append(command.split(" ")[0] + _second(command))
            literal = b""
            if size := re.search(r"\{(\d+)\}$", command):
                self._send("+ go ahead")
                literal = self.rfile.read(int(size[1]))
                self.rfile.readline()
            self._send(f"{tag} {self._answer(command, literal)}")
            if command == "LOGOUT":
                return

    def _answer(self, command: str, literal: bytes) -> str:
        server = self.server
        match command.split():
            case ["CAPABILITY"]:
                self._send("* CAPABILITY IMAP4REV1 X-GM-EXT-1")
            case ["LOGIN", _, password]:
                if password.strip('"') != server.password:
                    return f"NO wrong password {password}"
            case ["LIST", *_]:
                self._send(r'* LIST (\HasNoChildren) "/" "INBOX"')
                self._send(r'* LIST (\All \HasNoChildren) "/" "[Gmail]/Alle Nachrichten"')
                self._send(r'* LIST (\Junk \HasNoChildren) "/" "[Gmail]/Spam"')
                self._send(r'* LIST (\Drafts \HasNoChildren) "/" "[Gmail]/Entw&APw-rfe"')
            case ["EXAMINE", *folder]:
                self.mails = server.spam if "Spam" in folder[-1] else server.mails
                self._send(f"* {len(self.mails)} EXISTS")
                return "OK [READ-ONLY] done"
            case ["UID", "SEARCH", *_]:
                query = literal.decode()
                server.searches.append(query)
                phrase = query.split('"')[1].casefold() if '"' in query else ""
                found = [
                    str(n) for n, m in enumerate(self.mails, 1) if phrase in m.decode().casefold()
                ]
                self._send(" ".join(["* SEARCH", *found]))
            case ["UID", "FETCH", number, *_]:
                raw = self.mails[int(number) - 1]
                self._send(
                    f'* {number} FETCH (UID {number} INTERNALDATE "{server.arrived}"'
                    f" BODY[]<0> {{{len(raw)}}}"
                )
                self.wfile.write(raw + b")\r\n")
            case ["APPEND", *_]:
                server.drafts.append(literal)
            case ["LOGOUT"]:
                self._send("* BYE")
            case _:
                return "BAD not allowed in these tests"
        return "OK done"

    def _send(self, text: Any) -> None:
        self.wfile.write(f"{text}\r\n".encode())


def _second(command: str) -> str:
    words = command.split(" ")
    return f" {words[1]}" if words[0] == "UID" else ""
