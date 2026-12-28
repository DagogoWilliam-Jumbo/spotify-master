# spotify-master

A chat agent for your Spotify. It can:

- **Playback:** play, pause, skip, queue, volume, shuffle and switch device (Premium).
- **Playlists:** create, rename, reorder, add, remove, merge, de-duplicate, copy Liked Songs.
- **Library:** save songs and albums, follow artists, record songs that become unavailable.
- **Discovery:** use your most played and recently played.
- **Memory:** remember your preferences.
- **Routines:** add new likes to "My Liked Songs" every night.
- **Chat:** in the terminal, or a web page with voice input where the browser supports it.

It cannot change your account or payment details, or play songs Spotify does not offer you.

## Before you use it

Spotify's [developer policy](https://developer.spotify.com/policy) (version effective
7 January 2027) says not to create an AI agent or assistant on its platform, or to
ingest Spotify content into an AI model. It also bans voice control. This project does all
three. Spotify may revoke
the app's access.

## Set up

1. At <https://developer.spotify.com/dashboard>, create an app with the Web API and the
   redirect URI `http://127.0.0.1:8888/callback`. New apps need a Premium account.
2. Put your app's Client ID in a file named `.env`:

   ```
   SPOTIFY_CLIENT_ID=your-client-id
   ```

3. Sign in to the Claude API: `ant auth login` (ant CLI:
   <https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart>), or add
   `ANTHROPIC_API_KEY=...` to `.env`. API use is billed to your Claude Console account.
4. Install and run:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   .venv/bin/python web.py
   ```

   `agent.py` runs the same chat in the terminal.

Your browser opens for Spotify sign-in the first time. The token is saved in
`.spotify_token.json`; delete that file to sign out.

## Nightly routine (macOS)

```bash
.venv/bin/python routines.py run
.venv/bin/python routines.py schedule
.venv/bin/python routines.py unschedule
```

Try `run` first. macOS may block a scheduled job from reading the Documents folder;
check `routines.log` after the first night.

## Memory

The agent keeps your chats in `.chat.json` (ignored by git) and gives Claude the last 20 exchanges.
Delete that file and restart to start over. Lasting preferences are separate: ask it to remember or forget them.

## Mac app

```bash
.venv/bin/python make_app.py
```

Creates "Spotify Agent" in your Applications folder (in your home folder). It opens in its own window and starts the agent. Closing the window keeps the agent running for your phone; quit the app (Cmd-Q) to stop it.

## iPhone

Your Mac does the work, so it must be on with the agent running.

1. Install [Tailscale](https://tailscale.com/download) on the Mac and iPhone and sign in to the same account.
2. Run `tailscale serve --bg 8765` on the Mac. Never use `tailscale funnel`, which is public.
3. Restart the agent. Open the `https://...ts.net` address on the iPhone in Safari,
   then Share, Add to Home Screen. Use the keyboard microphone to speak.

`tailscale serve --https=443 off` turns phone access off.

## Test

```bash
.venv/bin/python -m unittest
```
