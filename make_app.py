"""Build "Spotify Agent.app" in ~/Applications (macOS). Run again if this folder moves.

Needs Apple's command line tools (xcode-select --install).
"""

import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path.home() / "Applications" / "Spotify Agent.app"
LOG = Path.home() / "Library/Logs/spotify-agent.log"

INFO = {
    "CFBundleName": "Spotify Agent",
    "CFBundleIdentifier": "local.spotify-agent",
    "CFBundleExecutable": "SpotifyAgent",
    "CFBundleIconFile": "icon",
    "CFBundlePackageType": "APPL",
    "NSHighResolutionCapable": True,
    # Lets the window load the page from this Mac over plain http.
    "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    "NSMicrophoneUsageDescription": "Spotify Agent listens when you press the microphone button.",
    "NSSpeechRecognitionUsageDescription": "Spotify Agent turns what you say into a request.",
    "AgentFolder": str(HERE),
    "AgentPython": sys.executable,
    "AgentLog": str(LOG),
}


def make_icon(target):
    """Turn icon.swift's drawing into the sizes macOS asks for."""
    with tempfile.TemporaryDirectory() as folder:
        sizes = Path(folder) / "icon.iconset"
        sizes.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                picture = sizes / f"icon_{size}x{size}{suffix}.png"
                subprocess.run(["swift", str(HERE / "icon.swift"), str(size * scale), str(picture)], check=True)
        subprocess.run(["iconutil", "-c", "icns", "-o", str(target), str(sizes)], check=True)


if __name__ == "__main__":
    shutil.rmtree(APP, ignore_errors=True)
    programs = APP / "Contents/MacOS"
    programs.mkdir(parents=True)
    with open(APP / "Contents/Info.plist", "wb") as file:
        plistlib.dump(INFO, file)
    (APP / "Contents/Resources").mkdir()
    make_icon(APP / "Contents/Resources/icon.icns")
    subprocess.run(["swiftc", "-O", "-o", str(programs / INFO["CFBundleExecutable"]), str(HERE / "app.swift")], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", str(APP)], check=True)
    print(f"Created {APP}")
