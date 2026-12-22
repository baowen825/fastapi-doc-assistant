"""Same-user pairing for a single, explicitly enabled loopback assistant."""
import hmac
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import tempfile


def default_file():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
    root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "FastAPI-Assistant" / "pairings-v1.json"


def valid_project(name):
    return isinstance(name, str) and name != "demo" and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name)


class Pairings:
    """Only the local workbench writes. No diagnostics are persisted here."""
    def __init__(self, path=None):
        self.path = path or default_file()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or len(data) > 20:
            raise ValueError("Invalid local pairing file")
        for name, pair in data.items():
            if (not valid_project(name) or not isinstance(pair, dict)
                    or not isinstance(pair.get("secret"), str) or not re.fullmatch("[a-f0-9]{64}", pair["secret"])
                    or type(pair.get("port")) is not int or not 1 <= pair["port"] <= 65535):
                raise ValueError("Invalid project pairing")
        return data

    def get(self, name):
        return self._read().get(name) if valid_project(name) else None

    def names(self, port):
        return sorted(k for k, v in self._read().items() if v["port"] == port)

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False,
                                         encoding="utf-8") as file:
            json.dump(data, file)
        temporary = Path(file.name)
        try:
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def add(self, name, port):
        if not valid_project(name):
            raise ValueError("Invalid project")
        data = self._read()
        if name in data or len(data) >= 20:
            raise FileExistsError
        data[name] = {"port": port, "secret": secrets.token_hex(32)}
        self._save(data)

    def remove(self, name, port):
        data = self._read()
        if name not in data or data[name]["port"] != port:
            raise KeyError(name)
        del data[name]
        self._save(data)


def proof(secret, purpose, content):
    return hmac.digest(bytes.fromhex(secret), purpose + b"\0" + content, "sha256").hex()


def paired_sender(project):
    name = project or os.environ.get("FASTAPI_ASSISTANT_PROJECT")
    try:
        pair = Pairings().get(name)
    except (OSError, ValueError):
        return None
    if pair is None:
        return None

    def send(event):
        # Authenticate the current listener before sending any diagnostic. No proxies,
        # redirects, external hostnames or reconnect to a different process.
        connection = HTTPConnection("127.0.0.1", pair["port"], timeout=0.7)
        try:
            nonce = secrets.token_hex(16)
            connection.request("GET", "/ask/plugin/identity",
                               headers={"X-Project": name, "X-Nonce": nonce})
            response = connection.getresponse()
            expected = proof(pair["secret"], b"workbench", nonce.encode())
            if (response.status != 204 or response.read(1)
                    or not hmac.compare_digest(response.getheader("X-Proof", ""), expected)):
                raise ConnectionError("Unpaired assistant")
            connection.auto_open = False
            body = event.model_dump_json(exclude_none=True).encode()
            connection.request("POST", "/ask/plugin/events", body=body, headers={
                "Content-Type": "application/json", "X-Project": name,
                "X-Proof": proof(pair["secret"], b"event", body),
            })
            if connection.getresponse().status != 204:
                raise ConnectionError("Diagnostic skipped")
        finally:
            connection.close()
    return send
