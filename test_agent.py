"""Offline tests: no Spotify or Claude account needed."""

import inspect
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import agent
import routines
import spotify as spotify_module
import web
from spotify import Spotify, playlist_id


class FakeSpotify(Spotify):
    def __init__(self, liked):
        self.liked = liked
        self.calls = []

    def request(self, method, path, params=None, body=None):
        self.calls.append((method, path, body))
        if path == "/me/tracks":
            return {"items": [{"track": t} for t in self.liked[:50]], "next": "https://next"}
        if path == "https://next":
            return {"items": [{"track": t} for t in self.liked[50:]], "next": None}
        if path == "/me/playlists":
            return {"id": "p1", "name": body["name"], "external_urls": {"spotify": "u"}}
        return {}


def track(i, **extra):
    return {"uri": f"spotify:track:{i}", "name": str(i), "artists": [{"name": "a"}], **extra}


class Tests(unittest.TestCase):
    def test_playlist_id_forms(self):
        for value in ("abc", "spotify:playlist:abc", "https://open.spotify.com/playlist/abc?si=1"):
            self.assertEqual(playlist_id(value), "abc")

    def test_copy_liked_songs_pages_batches_and_reports(self):
        liked = [track(i) for i in range(230)]
        liked[3] = track(3, is_playable=False)
        liked[4] = track(4, is_local=True)
        spotify = FakeSpotify(liked)
        result = spotify.copy_liked_songs("Copy")
        batches = [b["uris"] for m, p, b in spotify.calls if p == "/playlists/p1/items"]
        self.assertEqual([len(b) for b in batches], [100, 100, 29])
        self.assertEqual(result["added"], 229)
        self.assertEqual(result["skipped_local_or_missing"], 1)
        self.assertEqual(len(result["added_but_marked_unplayable"]), 1)

    def test_remove_needs_approval(self):
        spotify = FakeSpotify([])
        block = NS(id="t", name="remove_tracks", input={"playlist": "p1", "uris": ["x"]})
        with mock.patch("builtins.input", return_value="n"):
            result = agent.run_tool(spotify, block, agent.ask_in_terminal)
        self.assertIn("declined", result["content"])
        self.assertEqual(spotify.calls, [])

    def test_tool_loop_returns_results_to_claude(self):
        use = NS(type="tool_use", id="t1", name="create_playlist", input={"name": "Gym"})
        replies = [
            NS(stop_reason="tool_use", content=[use]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="Done")]),
        ]
        client = NS(beta=NS(messages=NS(create=lambda **kwargs: replies.pop(0))))
        messages = [{"role": "user", "content": "make Gym"}]
        self.assertEqual(agent.answer(client, FakeSpotify([]), messages), "Done")
        self.assertEqual(messages[2]["content"][0]["tool_use_id"], "t1")

    def test_every_tool_matches_its_function(self):
        for tool in agent.TOOLS:
            function = agent.LOCAL_TOOLS.get(tool["name"]) or getattr(FakeSpotify([]), tool["name"])
            parameters = inspect.signature(function).parameters
            schema = tool["input_schema"]
            self.assertLessEqual(set(schema["properties"]), set(parameters), tool["name"])
            needed = {n for n, p in parameters.items() if p.default is p.empty}
            self.assertLessEqual(needed, set(schema["required"]), tool["name"])

    def test_library_uses_query_in_batches_of_40(self):
        spotify = FakeSpotify([])
        spotify.request = mock.Mock(return_value={})
        spotify.save_to_library([f"u{i}" for i in range(85)])
        sizes = [len(c.args[2]["uris"].split(",")) for c in spotify.request.call_args_list]
        self.assertEqual(sizes, [40, 40, 5])

    def test_player_calls(self):
        spotify = FakeSpotify([])
        spotify.play(["spotify:track:1"], device_id="d")
        spotify.set_volume(150)
        self.assertEqual(spotify.calls[0], ("PUT", "/me/player/play", {"uris": ["spotify:track:1"]}))
        self.assertEqual(spotify.calls[1][1], "/me/player/volume")

    def test_sync_adds_only_new_songs_and_does_not_repeat(self):
        spotify = FakeSpotify([])
        spotify.list_playlists = lambda: [{"id": "p1", "name": "My Liked Songs"}]
        spotify.playlist_tracks = lambda p: [track(1)]
        spotify.pages = lambda path, limit: iter([{"track": track(1)}, {"track": track(2)}])
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(spotify_module, "SYNC_FILE", Path(folder, "s.json")):
                self.assertEqual(spotify.sync_liked_songs()["added"], 1)
                self.assertEqual(spotify.sync_liked_songs()["added"], 0)

    def test_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(agent, "PREFERENCES_FILE", Path(folder, "p.json")):
                agent.remember("No slow songs")
                self.assertIn("No slow songs", agent.system_prompt())
                self.assertEqual(agent.forget("slow"), {"removed": 1})
                self.assertEqual(agent.system_prompt(), agent.SYSTEM)

    def test_web_page_needs_token_and_local_host_and_confirms(self):
        chat = NS(send=lambda text, confirm: "removed" if confirm("Sure?") else "kept")
        server = web.make_server(web.Session(chat), port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(path, body=None, headers={}):
            data = None if body is None else json.dumps(body).encode()
            request = urllib.request.Request(base + path, data=data, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, response.read().decode()
            except urllib.error.HTTPError as error:
                return error.code, ""

        page = call("/")[1]
        auth = {"X-Token": page.split('const token = "')[1].split('"')[0]}
        self.assertEqual(call("/state")[0], 403)
        self.assertEqual(call("/chat", {"text": "hi"})[0], 403)
        self.assertEqual(call("/", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(call("/chat", {"text": "remove it"}, auth)[0], 202)

        def wait(check):
            for _ in range(100):
                state = json.loads(call("/state", headers=auth)[1])
                if check(state):
                    return state
                time.sleep(0.02)
            self.fail("timed out")

        question = wait(lambda s: s["question"])["question"]
        call("/confirm", {"id": question["id"], "yes": True}, auth)
        self.assertEqual(wait(lambda s: not s["busy"])["log"][-1]["text"], "removed")

    def test_phone_needs_tailscale_identity(self):
        server = web.make_server(web.Session(None), port=0, phone_host="mac.example.ts.net")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def status(headers):
            url = f"http://127.0.0.1:{server.server_address[1]}/"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as error:
                return error.code

        phone = {"Host": "mac.example.ts.net"}
        self.assertEqual(status(phone), 403)
        self.assertEqual(status({**phone, "Tailscale-User-Login": "me"}), 200)

    def test_buttons_fall_back_to_an_open_device(self):
        def pause(device_id=""):
            if not device_id:
                raise spotify_module.SpotifyError("404 NO_ACTIVE_DEVICE")
            used.append(device_id)

        used = []
        speaker = NS(pause=pause, devices=lambda: [{"id": "d1"}])
        self.assertEqual(web.press(speaker, "pause"), "")
        self.assertEqual(used, ["d1"])
        speaker.devices = lambda: []
        self.assertIn("Open Spotify", web.press(speaker, "pause"))

    def test_repeat_button_sends_the_mode(self):
        spotify = FakeSpotify([])
        self.assertEqual(web.press(spotify, "repeat-track"), "")
        self.assertEqual(spotify.calls[0][1], "/me/player/repeat")

    def test_playing_source_is_named_and_looked_up_once(self):
        spotify = FakeSpotify([])
        spotify.request = mock.Mock(return_value={"name": "Gym"})
        context = {"type": "playlist", "uri": "spotify:playlist:abc"}
        self.assertEqual(spotify.playing_from(context), "Playlist: Gym")
        self.assertEqual(spotify.playing_from(context), "Playlist: Gym")
        spotify.request.assert_called_once_with("GET", "/playlists/abc")
        self.assertEqual(spotify.playing_from({"type": "collection", "uri": "x"}), "Liked Songs")
        self.assertEqual(spotify.playing_from(None), "")

    def test_screen_buttons_check_what_the_page_sends(self):
        spotify = FakeSpotify([])
        self.assertEqual(web.press(spotify, "like", "spotify:track:1"), "")
        self.assertTrue(spotify.is_liked("spotify:track:1"))
        for button, value in (("like", "http://x"), ("seek", "5"), ("delete-all", None)):
            with self.assertRaises(ValueError):
                web.press(spotify, button, value)

    def test_chats_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(agent, "answer", return_value="Paused."):
            saved = Path(folder, "chat.json")
            agent.Chat(None, None, saved).send("pause")
            again = agent.Chat(None, None, saved)
        self.assertEqual(again.messages, [{"role": "user", "content": "pause"},
                                          {"role": "assistant", "content": "Paused."}])
        self.assertEqual([e["text"] for e in web.Session(again).log], ["pause", "Paused."])

    def test_deleting_a_playlist_asks_by_name_first(self):
        spotify = FakeSpotify([])
        spotify.request = mock.Mock(return_value={"name": "Gym"})
        block = NS(id="1", name="delete_playlist", input={"playlist": "abc"})
        asked = []
        result = agent.run_tool(spotify, block, lambda q: asked.append(q) or False)
        self.assertEqual(asked, ["Delete the playlist 'Gym'?"])
        self.assertIn("declined", result["content"])
        spotify.request.assert_called_once_with("GET", "/playlists/abc")
        agent.run_tool(spotify, block, lambda q: True)
        spotify.request.assert_called_with("DELETE", "/me/library", {"uris": "spotify:playlist:abc"})

    def test_new_order_waits_for_the_song_to_end(self):
        spotify = FakeSpotify([])
        state = {"item": {"uri": "spotify:track:now", "duration_ms": 200000}, "progress_ms": 5000,
                 "is_playing": True, "shuffle_state": False}
        queue = {"queue": [{"uri": "spotify:track:a", "name": "A"}, {"uri": "spotify:track:b", "name": "B"}]}
        spotify.request = mock.Mock(side_effect=lambda method, path, *a: state if path == "/me/player" else queue)
        wanted = ["spotify:track:b", "spotify:track:a"]
        played = lambda: [c for c in spotify.request.call_args_list if c.args[1] == "/me/player/play"]
        with mock.patch("threading.Thread"):
            self.assertEqual(web.press(spotify, "arrange", wanted), "Your new order starts when this song ends.")
        pending = spotify._pending
        self.assertEqual([s["name"] for s in spotify.get_queue()["next"]], ["B", "A"])
        self.assertEqual(spotify._check_pending(pending), 3)
        self.assertEqual(played(), [])  # the current song is left alone
        state["progress_ms"] = 199000
        self.assertIsNone(spotify._check_pending(pending))
        self.assertEqual(played()[0].args[3], {"uris": wanted})
        with self.assertRaises(ValueError):
            web.press(spotify, "arrange", ["http://x"])

    def test_waiting_order_is_dropped_if_you_play_something_else(self):
        spotify = FakeSpotify([])
        spotify.request = mock.Mock(return_value={"item": {"uri": "spotify:track:other"}})
        pending = spotify._pending = {"after": "spotify:track:now", "then": "spotify:track:a", "uris": [], "device": ""}
        self.assertIsNone(spotify._check_pending(pending))
        self.assertIsNone(spotify._pending)
        spotify.request.assert_called_once()

    def test_nightly_job(self):
        job = routines.job()
        self.assertEqual(job["ProgramArguments"][-1], "run")
        self.assertEqual(job["StartCalendarInterval"]["Hour"], 21)


if __name__ == "__main__":
    unittest.main()
