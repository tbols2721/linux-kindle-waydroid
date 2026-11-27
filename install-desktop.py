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
command = exec_argument(launcher)
data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
entry = data / "applications/kindle-android.desktop"
entry.parent.mkdir(parents=True, exist_ok=True)
entry.write_text(
    "[Desktop Entry]\nType=Application\nName=Kindle for Android\n"
    "Comment=Read Kindle books in the local Android app\n"
    f"Exec={command}\nIcon=waydroid\nTerminal=false\n"
    "Categories=Office;Viewer;\nActions=Reopen;\n"
    "\n[Desktop Action Reopen]\nName=Reopen Kindle\n"
    f"Exec={command} --reopen\n"
)
# The classic XFCE applications menu hides Desktop Action groups.
entry.with_name("kindle-android-reopen.desktop").write_text(
    "[Desktop Entry]\nType=Application\nName=Reopen Kindle\n"
    "Comment=Bring the Android Kindle app back to the reader window\n"
    f"Exec={command} --reopen\nIcon=waydroid\nTerminal=false\n"
    "Categories=Office;Viewer;\nOnlyShowIn=XFCE;\n"
)
print("Installed the Kindle for Android launcher and Reopen Kindle action.")
