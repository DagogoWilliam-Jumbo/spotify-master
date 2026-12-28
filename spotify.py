"""Small Spotify Web API client: sign-in (PKCE) and the playlist actions."""

import base64
import hashlib
import json
import os
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import certifi

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = " ".join(
    [
        "playlist-read-private",
        "playlist-modify-private",
        "playlist-modify-public",
        "user-library-read",
        "user-library-modify",
        "user-follow-modify",
        "user-read-playback-state",
        "user-modify-playback-state",
        "user-top-read",
        "user-read-recently-played",
    ]
)
TOKEN_FILE = Path(__file__).with_name(".spotify_token.json")
SYNC_FILE = Path(__file__).with_name(".synced.json")
UNAVAILABLE_FILE = Path(__file__).with_name(".unavailable.json")


# python.org's macOS Python has no root certificates until they are installed.
TLS = ssl.create_default_context(cafile=certifi.where())


class SpotifyError(Exception):
    pass


def playlist_id(value):
    """Accept a playlist ID, URI or link and return the bare ID."""
    value = value.strip().split("?")[0].rstrip("/")
    return value.replace(":", "/").split("/")[-1]


def chunks(items, size=100):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _token_request(fields):
    request = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(fields).encode())
    try:
        with urllib.request.urlopen(request, timeout=30, context=TLS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise SpotifyError(f"Sign-in failed ({error.code}): {error.read().decode()}") from error
    except urllib.error.URLError as error:
        raise SpotifyError(f"Could not reach Spotify: {error.reason}") from error


def _wait_for_code(state):
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            query = dict(urllib.parse.parse_qsl(url.query))
            if url.path != "/callback" or query.get("state") != state:
                self.send_error(404)
                return
            result.update(query)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"You can close this tab and return to the terminal.")

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 8888), Callback) as server:
        server.timeout = 1
        deadline = time.time() + 300
        while not result and time.time() < deadline:
            server.handle_request()
    if "code" not in result:
        raise SpotifyError(f"Sign-in was not completed: {result.get('error', 'timed out')}")
    return result["code"]


class Spotify:
    def __init__(self, client_id, interactive=True):
        self.client_id = client_id
        self.interactive = interactive  # False for scheduled runs: never open a browser
        self.token = self._load()

    def _load(self):
        return json.loads(TOKEN_FILE.read_text()) if TOKEN_FILE.exists() else None

    def ensure_login(self):
        granted = set((self.token or {}).get("scope", "").split())
        if not self.token or not set(SCOPES.split()) <= granted:
            if not self.interactive:
                raise SpotifyError("Not signed in. Run: python web.py")
            self.login()

    def _save(self, token):
        token["expires_at"] = time.time() + token["expires_in"] - 60
        # Spotify does not always send a new refresh token; keep the old one.
        if "refresh_token" not in token and self.token:
            token["refresh_token"] = self.token["refresh_token"]
        self.token = token
        descriptor = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(token, handle)

    def login(self):
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        url = AUTHORIZE_URL + "?" + urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPES,
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )
        print("Opening Spotify sign-in. If nothing opens, visit:\n" + url)
        webbrowser.open(url)
        code = _wait_for_code(state)
        self._save(
            _token_request(
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": self.client_id,
                    "code_verifier": verifier,
                }
            )
        )

    def _access_token(self):
        if not self.token:
            self.ensure_login()
        if time.time() >= self.token["expires_at"]:
            # Another process (the nightly routine) may have refreshed it already.
            self.token = self._load() or self.token
        if time.time() >= self.token["expires_at"]:
            self._save(
                _token_request(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self.token["refresh_token"],
                        "client_id": self.client_id,
                    }
                )
            )
        return self.token["access_token"]

    def request(self, method, path, params=None, body=None):
        url = path if path.startswith("https://") else API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for _ in range(5):
            request = urllib.request.Request(
                url,
                method=method,
                data=None if body is None else json.dumps(body).encode(),
                headers={
                    "Authorization": f"Bearer {self._access_token()}",
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=30, context=TLS) as response:
                    payload = response.read()
                    try:
                        return json.loads(payload) if payload else {}
                    except ValueError:
                        return {}  # some player calls answer with plain text
            except urllib.error.HTTPError as error:
                if error.code == 429:
                    wait = int(error.headers.get("Retry-After", "2"))
                    if wait <= 60:
                        time.sleep(wait)
                        continue
                raise SpotifyError(f"Spotify error {error.code}: {error.read().decode()}") from error
            except urllib.error.URLError as error:
                raise SpotifyError(f"Could not reach Spotify: {error.reason}") from error
        raise SpotifyError("Spotify is rate limiting requests. Try again later.")

    def pages(self, path, limit):
        page = self.request("GET", path, {"limit": limit})
        while True:
            yield from page["items"]
            if not page.get("next"):
                return
            page = self.request("GET", page["next"])

    # Actions

    def search(self, query, kind="track"):
        if kind not in ("track", "artist", "album", "playlist"):
            raise ValueError("kind must be track, artist, album or playlist")
        found = self.request("GET", "/search", {"q": query, "type": kind, "limit": 10})
        return [describe(item) for item in found[kind + "s"]["items"] if item]

    def list_playlists(self):
        return [
            {"id": p["id"], "name": p["name"]} for p in self.pages("/me/playlists", 50) if p
        ]

    def playlist_tracks(self, playlist):
        entries = self.pages(f"/playlists/{playlist_id(playlist)}/items", 100)
        return [describe(e["item"]) for e in entries if e.get("item")]

    def create_playlist(self, name, description="", public=False):
        made = self.request(
            "POST",
            "/me/playlists",
            body={"name": name, "description": description, "public": public},
        )
        return {"id": made["id"], "name": made["name"], "url": made["external_urls"]["spotify"]}

    def add_tracks(self, playlist, uris):
        added = 0
        for batch in chunks(uris):
            self.request("POST", f"/playlists/{playlist_id(playlist)}/items", body={"uris": batch})
            added += len(batch)
        return {"added": added}

    def remove_tracks(self, playlist, uris):
        for batch in chunks(uris):
            self.request(
                "DELETE",
                f"/playlists/{playlist_id(playlist)}/items",
                body={"items": [{"uri": uri} for uri in batch]},
            )
        return {"removed_uris": len(uris)}

    def copy_liked_songs(self, name):
        """Copy every liked song the API returns into a new private playlist."""
        saved = [entry.get("track") for entry in self.pages("/me/tracks", 50)]
        usable = [t for t in saved if t and t.get("uri") and not t.get("is_local")]
        playlist = self.create_playlist(name, "A copy of my Liked Songs")
        self.add_tracks(playlist["id"], [t["uri"] for t in usable])
        return {
            "playlist": playlist,
            "liked_songs_returned": len(saved),
            "added": len(usable),
            "skipped_local_or_missing": len(saved) - len(usable),
            "added_but_marked_unplayable": [
                describe(t) for t in usable if t.get("is_playable") is False
            ],
        }


    # Playback (needs Premium and an open Spotify app)

    def _player(self, method, path, device_id="", body=None, **params):
        if device_id:
            params["device_id"] = device_id
        self.request(method, "/me/player" + path, params or None, body)
        return {"ok": True}

    def devices(self):
        return self.request("GET", "/me/player/devices").get("devices", [])

    def now_playing(self):
        state = self.request("GET", "/me/player")
        if not state.get("item"):
            return {"playing": False}
        return {
            "playing": state.get("is_playing"),
            "track": describe(state["item"]),
            "device": state.get("device", {}).get("name"),
            "repeat": state.get("repeat_state", "off"),
            "art": cover(state["item"]),
            "album": state["item"].get("album", {}).get("name", ""),
            "source": self.playing_from(state.get("context")),
            "progress_ms": state.get("progress_ms") or 0,
            "duration_ms": state["item"].get("duration_ms") or 0,
            "shuffle": bool(state.get("shuffle_state")),
            "liked": self.is_liked(state["item"].get("uri", "")),
        }

    def is_liked(self, uri):
        if not uri.startswith("spotify:track:"):
            return False
        known = self.__dict__.setdefault("_liked", {})
        if uri not in known:
            try:
                found = self.request("GET", "/me/library/contains", {"uris": uri})
            except SpotifyError:
                return False
            known[uri] = bool(found and found[0])
        return known[uri]

    def seek(self, position_ms, device_id=""):
        return self._player("PUT", "/seek", device_id, position_ms=max(0, int(position_ms)))

    def playing_from(self, context):
        """The playlist, album or artist the song is playing from, in words."""
        if not context:
            return ""
        kind, uri = context.get("type"), context.get("uri", "")
        if kind == "collection":
            return "Liked Songs"
        if kind not in ("playlist", "album", "artist"):
            return ""
        names = self.__dict__.setdefault("_source_names", {})
        if uri not in names:  # the page asks every few seconds, so look each one up once
            try:
                found = self.request("GET", f"/{kind}s/{uri.split(':')[-1]}")
                names[uri] = f"{kind.title()}: {found['name']}"
            except (SpotifyError, KeyError):
                names[uri] = kind.title()  # some of Spotify's own playlists can't be read
        return names[uri]

    def play(self, uris=None, context_uri="", device_id=""):
        """Play the given tracks or album/playlist/artist; with neither, resume."""
        body = {}
        if uris:
            body["uris"] = uris
        elif context_uri:
            body["context_uri"] = context_uri
        result = self._player("PUT", "/play", device_id, body or None)
        if body:  # choosing something else drops a new order that was still waiting
            self._pending = None
        return result

    def pause(self, device_id=""):
        return self._player("PUT", "/pause", device_id)

    def skip_next(self, device_id=""):
        if self._pending:  # skipping goes straight to the new order
            return self._start_pending(self._pending, device_id)
        return self._player("POST", "/next", device_id)

    def skip_previous(self, device_id=""):
        return self._player("POST", "/previous", device_id)

    def queue(self, uris, device_id=""):
        """Add songs to the queue, one at a time so they keep their order."""
        for uri in uris:
            self._player("POST", "/queue", device_id, uri=uri)
        return {"queued": len(uris)}

    # The queue. Spotify cannot move or remove queued songs, and replacing the list
    # restarts the current song, so a new order waits here until that song ends.
    _pending = None

    def _queue(self):
        found = self.request("GET", "/me/player/queue")
        return found.get("currently_playing"), found.get("queue", [])

    def get_queue(self, art=False):
        """The current song and what is next. Pictures are only for the page."""
        current, upcoming = self._queue()
        pending = self._pending
        songs = pending["songs"] if pending else [{**describe(i), "art": cover(i)} for i in upcoming]
        if not art:
            songs = [{key: value for key, value in song.items() if key != "art"} for song in songs]
        return {"now": describe(current) if current else None, "next": songs}

    def arrange_queue(self, uris, device_id=""):
        """Make these the songs that play next, once the current song ends."""
        state = self.request("GET", "/me/player")
        current = (state.get("item") or {}).get("uri")
        uris = list(uris)[:100]
        if not current:
            self.play(uris, device_id=device_id)
            return {"starts": "now"}
        upcoming = self._queue()[1]
        known = {item["uri"]: item for item in upcoming}
        if self._pending:
            known.update({song["uri"]: song for song in self._pending["songs"]})
        songs = []
        for uri in uris:
            item = known.get(uri) or self.request("GET", f"/tracks/{uri.split(':')[-1]}")
            songs.append({**describe(item), "art": item["art"] if "art" in item else cover(item)})
        self._pending = {
            "uris": uris,
            "songs": songs,
            "after": current,
            "then": upcoming[0]["uri"] if upcoming else None,  # what Spotify would play next
            "device": device_id,
        }
        threading.Thread(target=self._watch, args=(self._pending,), daemon=True).start()
        return {
            "starts": "when the current song ends",
            "shuffle_will_turn_off": bool(state.get("shuffle_state")),
        }

    def _start_pending(self, pending, device_id=""):
        device_id = device_id or pending["device"]
        if self.request("GET", "/me/player").get("shuffle_state"):
            self.set_shuffle(False, device_id)  # shuffle would undo the order
        return self.play(pending["uris"], device_id=device_id)

    def _check_pending(self, pending):
        """Start a waiting order if it is time. Returns seconds to wait, or None when done."""
        if self._pending is not pending:
            return None
        state = self.request("GET", "/me/player")
        item = state.get("item")
        if not item:
            return 3
        if item["uri"] != pending["after"]:
            if item["uri"] == pending["then"]:  # the song ended or was skipped
                self._start_pending(pending)
            else:  # you chose something else, so leave it alone
                self._pending = None
            return None
        left = (item.get("duration_ms", 0) - (state.get("progress_ms") or 0)) / 1000
        if state.get("is_playing") and state.get("repeat_state") != "track" and left <= 1.5:
            self._start_pending(pending)
            return None
        return max(0.5, min(3, left - 1))

    def _watch(self, pending):
        while True:
            try:
                wait = self._check_pending(pending)
            except SpotifyError:
                wait = 5
            if wait is None:
                return
            time.sleep(wait)

    def set_volume(self, percent, device_id=""):
        percent = max(0, min(100, int(percent)))
        return self._player("PUT", "/volume", device_id, volume_percent=percent)

    def set_shuffle(self, on, device_id=""):
        return self._player("PUT", "/shuffle", device_id, state="true" if on else "false")

    def set_repeat(self, mode, device_id=""):
        if mode not in ("off", "context", "track"):
            raise ValueError("mode must be off, context or track")
        return self._player("PUT", "/repeat", device_id, state=mode)

    def switch_device(self, device_id):
        return self._player("PUT", "", body={"device_ids": [device_id]})

    # More playlist tools

    def rename_playlist(self, playlist, name, description=""):
        body = {"name": name}
        if description:
            body["description"] = description
        self.request("PUT", f"/playlists/{playlist_id(playlist)}", body=body)
        return {"ok": True}

    def playlist_name(self, playlist):
        return self.request("GET", f"/playlists/{playlist_id(playlist)}")["name"]

    def delete_playlist(self, playlist):
        """Take a playlist out of the user's library, which is how Spotify deletes one."""
        self._library("DELETE", [f"spotify:playlist:{playlist_id(playlist)}"])
        return {"deleted": True}

    def move_tracks(self, playlist, range_start, insert_before, range_length=1):
        body = {
            "range_start": range_start,
            "insert_before": insert_before,
            "range_length": range_length,
        }
        self.request("PUT", f"/playlists/{playlist_id(playlist)}/items", body=body)
        return {"ok": True}

    def combine_playlists(self, playlists, name):
        """New playlist with every track of the sources, each once. Sources are untouched."""
        uris = [t["uri"] for p in playlists for t in self.playlist_tracks(p)]
        unique = [u for u in dict.fromkeys(uris) if u and not u.startswith("spotify:local:")]
        made = self.create_playlist(name)
        self.add_tracks(made["id"], unique)
        return {
            "playlist": made,
            "added": len(unique),
            "duplicates_or_local_files_left_out": len(uris) - len(unique),
        }

    # Library, discovery and upkeep

    def _library(self, method, uris):
        for batch in chunks(uris, 40):
            self.request(method, "/me/library", {"uris": ",".join(batch)})
        return {"items": len(uris)}

    def save_to_library(self, uris):
        """Save songs or albums, or follow artists."""
        return self._library("PUT", uris)

    def remove_from_library(self, uris):
        return self._library("DELETE", uris)

    def top_items(self, kind="tracks", time_range="medium_term"):
        if kind not in ("tracks", "artists"):
            raise ValueError("kind must be tracks or artists")
        found = self.request("GET", f"/me/top/{kind}", {"time_range": time_range, "limit": 50})
        return [describe(item) for item in found["items"]]

    def recently_played(self):
        found = self.request("GET", "/me/player/recently-played", {"limit": 50})
        return [describe(entry["track"]) for entry in found["items"]]

    def sync_liked_songs(self, name="My Liked Songs"):
        """Add liked songs that are not in the named playlist yet."""
        existing = next((p for p in self.list_playlists() if p["name"] == name), None)
        target = existing["id"] if existing else self.create_playlist(name)["id"]
        state = read_json(SYNC_FILE, {})
        # The record stops a relinked or hand-removed song from being added again.
        known = set(state.get(target, []))
        known.update(t["uri"] for t in self.playlist_tracks(target))
        liked = [e.get("track") for e in self.pages("/me/tracks", 50)]
        new = [
            t["uri"] for t in liked
            if t and t.get("uri") and not t.get("is_local") and t["uri"] not in known
        ]
        self.add_tracks(target, new)
        state[target] = sorted(known.union(new))
        SYNC_FILE.write_text(json.dumps(state))
        return {"playlist": name, "added": len(new)}

    def check_unavailable(self):
        """Record liked songs Spotify marks unplayable, so their names are not lost."""
        log = read_json(UNAVAILABLE_FILE, {})
        current = []
        for entry in self.pages("/me/tracks", 50):
            track = entry.get("track")
            if track and track.get("is_playable") is False:
                current.append(describe(track))
        new = [t for t in current if t["uri"] not in log]
        for track in new:
            log[track["uri"]] = {**track, "first_seen": time.strftime("%Y-%m-%d")}
        UNAVAILABLE_FILE.write_text(json.dumps(log, indent=2))
        return {"unavailable_now": current, "newly_unavailable": len(new), "ever_recorded": len(log)}


def cover(item):
    """Address of the song's cover picture (the medium size), or ""."""
    images = item.get("album", {}).get("images") or item.get("images") or []
    return images[min(1, len(images) - 1)]["url"] if images else ""


def read_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def describe(track):
    """Keep only what is needed to talk about a track."""
    return {
        "uri": track.get("uri"),
        "name": track.get("name"),
        "artists": [a.get("name") for a in track.get("artists", [])],
    }
