"""Build "Spotify Agent.app" in ~/Applications (macOS). Run again if this folder moves."""

import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path.home() / "Applications" / "Spotify Agent.app"
LOG = Path.home() / "Library/Logs/spotify-agent.log"
URL = "http://127.0.0.1:8765"


def quoted(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def script():
    server = str(HERE / "web.py")
    listening = "lsof -ti tcp:8765 -sTCP:LISTEN >/dev/null"
    start = (
        f"{listening} || {{ nohup {shlex.quote(sys.executable)} {shlex.quote(server)} "
        f"--no-browser >> {shlex.quote(str(LOG))} 2>&1 & }}; "
        f"for i in $(seq 60); do {listening} && exit 0; sleep 0.5; done; exit 1"
    )
    window = f"open -a Safari {URL}"
    stop = f"pkill -f {shlex.quote(server + ' --no-browser')} || true"
    return f"""on openWindow()
    try
        do shell script {quoted(start)}
        do shell script {quoted(window)}
    on error
        display alert "Spotify Agent did not start" message {quoted("See " + str(LOG))}
    end try
end openWindow

on run
    openWindow()
end run

on reopen
    openWindow()
end reopen

on quit
    do shell script {quoted(stop)}
    continue quit
end quit
"""


if __name__ == "__main__":
    APP.parent.mkdir(exist_ok=True)
    # osacompile ignores -s (stay open) when the app already exists.
    shutil.rmtree(APP, ignore_errors=True)
    with tempfile.NamedTemporaryFile("w", suffix=".applescript") as source:
        source.write(script())
        source.flush()
        # -s keeps the app open, so quitting it also stops the agent.
        subprocess.run(["osacompile", "-s", "-o", str(APP), source.name], check=True)
    print(f"Created {APP}")
