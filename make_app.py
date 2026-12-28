"""Build "Spotify Agent.app" in ~/Applications (macOS). Run again if this folder moves.

Needs Apple's command line tools (xcode-select --install).
"""

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path.home() / "Applications" / "Spotify Agent.app"
LOG = Path.home() / "Library/Logs/spotify-agent.log"

INFO = {
    "CFBundleName": "Spotify Agent",
    "CFBundleIdentifier": "local.spotify-agent",
    "CFBundleExecutable": "SpotifyAgent",
    "CFBundlePackageType": "APPL",
    "NSHighResolutionCapable": True,
    # Lets the window load the page from this Mac over plain http.
    "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    "AgentFolder": str(HERE),
    "AgentPython": sys.executable,
    "AgentLog": str(LOG),
}


if __name__ == "__main__":
    shutil.rmtree(APP, ignore_errors=True)
    programs = APP / "Contents/MacOS"
    programs.mkdir(parents=True)
    with open(APP / "Contents/Info.plist", "wb") as file:
        plistlib.dump(INFO, file)
    subprocess.run(["swiftc", "-O", "-o", str(programs / INFO["CFBundleExecutable"]), str(HERE / "app.swift")], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", str(APP)], check=True)
    print(f"Created {APP}")
