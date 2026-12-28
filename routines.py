"""Upkeep that needs no AI.

    python routines.py run         sync new likes and record unavailable songs now
    python routines.py schedule    do that every night at 21:00 (macOS)
    python routines.py unschedule  stop doing it
"""

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from agent import connect_spotify
from spotify import SpotifyError

HERE = Path(__file__).resolve().parent
LABEL = "local.spotify-master.nightly"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def job():
    log = str(HERE / "routines.log")
    return {
        "Label": LABEL,
        # sys.executable keeps the virtual environment's Python.
        "ProgramArguments": [sys.executable, str(HERE / "routines.py"), "run"],
        "StartCalendarInterval": {"Hour": 21, "Minute": 0},
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def run():
    spotify = connect_spotify(interactive=False)
    stamp = time.strftime("%Y-%m-%d %H:%M")
    synced = spotify.sync_liked_songs()
    missing = spotify.check_unavailable()
    print(f"{stamp}: added {synced['added']} liked song(s); "
          f"{missing['newly_unavailable']} newly unavailable.")


def schedule():
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(job()))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", domain, str(PLIST)], capture_output=True)
    subprocess.run(["launchctl", "bootstrap", domain, str(PLIST)], check=True)
    print("Scheduled for 21:00 every day. Results go to routines.log.")


def unschedule():
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(PLIST)], capture_output=True)
    PLIST.unlink(missing_ok=True)
    print("Nightly routine removed.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    actions = {"run": run, "schedule": schedule, "unschedule": unschedule}
    if command not in actions:
        raise SystemExit(__doc__)
    try:
        actions[command]()
    except (SpotifyError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Routine failed: {error}")
