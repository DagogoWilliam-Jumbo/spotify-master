"""Chat page: http://127.0.0.1:8765, plus your own phone through Tailscale."""

import json
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anthropic

from agent import CHAT_FILE, Chat, connect_spotify
from spotify import SpotifyError

PORT = 8765
PAGE = Path(__file__).with_name("page.html")
CONFIRM_SECONDS = 120


class Session:
    """The conversation plus what the page needs to show. One request runs at a time."""

    def __init__(self, chat):
        self.chat = chat
        self.lock = threading.Lock()
        self.log = [
            {"who": who, "text": text}
            for exchange in getattr(chat, "history", [])
            for who, text in zip(("You", "Agent"), exchange)
        ]
        self.busy = False
        self.question = None
        self.decision = False
        self.decided = threading.Event()

    def state(self):
        with self.lock:
            return {"log": list(self.log), "busy": self.busy, "question": self.question}

    def start(self, text):
        with self.lock:
            if self.busy:
                return False
            self.busy = True
            self.log.append({"who": "You", "text": text})
        threading.Thread(target=self._work, args=(text,), daemon=True).start()
        return True

    def _work(self, text):
        reply = "Something went wrong. See the terminal."
        try:
            reply = self.chat.send(text, self.confirm)
        finally:
            with self.lock:
                self.log.append({"who": "Agent", "text": reply})
                self.busy = False

    def confirm(self, question):
        with self.lock:
            self.decided.clear()
            self.decision = False
            self.question = {"id": secrets.token_hex(4), "text": question}
        self.decided.wait(CONFIRM_SECONDS)  # no answer counts as no
        with self.lock:
            self.question = None
            return self.decision

    def decide(self, question_id, yes):
        with self.lock:
            if self.question and self.question["id"] == question_id:
                self.decision = yes is True
                self.decided.set()


def tailscale_name():
    """This Mac's private Tailscale address, or "" when Tailscale is not set up."""
    for command in (shutil.which("tailscale"), "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if not command:
            continue
        try:
            done = subprocess.run([command, "status", "--json"], capture_output=True, timeout=5)
            return json.loads(done.stdout)["Self"]["DNSName"].rstrip(".")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            continue
    return ""


BUTTONS = {
    "play": ("play", {}),
    "pause": ("pause", {}),
    "next": ("skip_next", {}),
    "previous": ("skip_previous", {}),
    **{f"repeat-{mode}": ("set_repeat", {"mode": mode}) for mode in ("off", "context", "track")},
    "shuffle-on": ("set_shuffle", {"on": True}),
    "shuffle-off": ("set_shuffle", {"on": False}),
}


def is_uri(value):
    return isinstance(value, str) and value.startswith("spotify:")


def action_for(button, value):
    """The method and settings for a button, checking anything the page sent with it."""
    if button in BUTTONS:
        return BUTTONS[button]
    if button == "seek" and isinstance(value, int):
        return "seek", {"position_ms": value}
    if button == "arrange" and isinstance(value, list) and value and all(map(is_uri, value)):
        return "arrange_queue", {"uris": value[:50]}
    if button == "device" and isinstance(value, str) and value:
        return "switch_device", {"device_id": value}
    if button in ("like", "unlike") and is_uri(value):
        method = "save_to_library" if button == "like" else "remove_from_library"
        return method, {"uris": [value]}
    raise ValueError("unknown button")


def press(spotify, button, value=None):
    """Run a playback button directly, without Claude. Returns a problem to show, or ""."""
    name, settings = action_for(button, value)
    action = getattr(spotify, name)
    try:
        try:
            result = action(**settings)
        except SpotifyError as error:
            if "NO_ACTIVE_DEVICE" not in str(error) or name == "switch_device":
                raise
            # Nothing is playing anywhere yet, so use the first device that is open.
            devices = [d for d in spotify.devices() if d.get("id")]
            if not devices:
                return "Open Spotify on your phone or Mac, then try again."
            result = action(**settings, device_id=devices[0]["id"])
    except SpotifyError as error:
        return str(error)[:200]
    if button == "arrange":
        # Spotify plays hand-queued songs first and lets no app move them.
        got = [song["uri"] for song in result["next"]]
        if got[:len(value)] != value[:len(got)]:
            return "Songs you queued by hand stay first, so that order could not be fully set."
        if result["shuffle_turned_off"]:
            return "Shuffle turned off to keep your order."
    if button in ("like", "unlike"):
        spotify.__dict__.setdefault("_liked", {})[value] = button == "like"
    return ""


def make_server(session, port=PORT, phone_host=""):
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body, kind="application/json"):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            # Refuses other host names, which blocks DNS rebinding from web pages.
            port = self.server.server_address[1]
            host = self.headers.get("Host")
            if phone_host and host == phone_host:
                # "tailscale serve" adds this for your own devices. Public (Funnel)
                # traffic does not carry it, so it stays locked out.
                return bool(self.headers.get("Tailscale-User-Login"))
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _trusted(self):
            sent = self.headers.get("X-Token", "")
            return self._local() and secrets.compare_digest(sent.encode(), token.encode())

        def do_GET(self):
            if self.path == "/" and self._local():
                self._send(200, PAGE.read_text().replace("__TOKEN__", token), "text/html")
            elif self.path == "/touch-icon.png" and self._local():  # the iPhone sends no token
                self._send(200, PAGE.with_name("touch-icon.png").read_bytes(), "image/png")
            elif self.path == "/state" and self._trusted():
                self._send(200, json.dumps(session.state()))
            elif self._trusted():
                self._data()
            else:
                self._send(403, "{}")

        def _data(self):
            spotify = session.chat.spotify
            pages = {
                "/playing": lambda: spotify.now_playing(),
                "/devices": lambda: spotify.devices(),
                "/queue": lambda: spotify.get_queue(art=True),
            }
            if self.path not in pages:
                return self._send(404, "{}")
            try:
                self._send(200, json.dumps(pages[self.path]()))
            except SpotifyError as error:
                self._send(502, json.dumps({"problem": str(error)[:200]}))

        def do_POST(self):
            if not self._trusted():
                return self._send(403, "{}")
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 10_000:
                    raise ValueError("bad length")
                body = json.loads(self.rfile.read(length))
                if self.path == "/chat":
                    text = body["text"].strip()
                    if not text:
                        raise ValueError("empty")
                    return self._send(202 if session.start(text) else 409, "{}")
                if self.path == "/player":
                    problem = press(session.chat.spotify, body["button"], body.get("value"))
                    return self._send(200, json.dumps({"problem": problem}))
                if self.path == "/confirm":
                    session.decide(body["id"], body["yes"])
                    return self._send(200, "{}")
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._send(400, "{}")
            self._send(404, "{}")

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    spotify = connect_spotify()
    phone = tailscale_name()
    server = make_server(Session(Chat(anthropic.Anthropic(), spotify, CHAT_FILE)), phone_host=phone)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Chat page: {url}  (Ctrl+C to stop)")
    if phone:
        print(f"On your phone: https://{phone}  (after: tailscale serve --bg {PORT})")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
