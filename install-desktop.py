#!/usr/bin/python3
"""Add this checkout to the current user's application menu."""
import os
from pathlib import Path


def exec_argument(path):
    # Escape both the desktop file string and its quoted Exec argument.
    value = str(path).replace("%", "%%")
    for char in ('\\', '"', '$', chr(96)):
        value = value.replace(char, '\\' + char)
    return '"' + value.replace('\\', '\\\\') + '"'


launcher = Path(__file__).resolve().with_name("launch-kindle-android.sh")
data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
entry = data / "applications/kindle-android.desktop"
entry.parent.mkdir(parents=True, exist_ok=True)
entry.write_text(
    "[Desktop Entry]\nType=Application\nName=Kindle for Android\n"
    "Comment=Read Kindle books in the local Android app\n"
    f"Exec={exec_argument(launcher)}\nIcon=waydroid\nTerminal=false\n"
    "Categories=Office;Viewer;\n"
)
print("Installed the Kindle for Android menu entry.")
