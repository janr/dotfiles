#!/usr/bin/env python3
"""Prepare an authenticated local Zen add-on for about:debugging."""
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent
config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hypr-streamdeck"
config.mkdir(mode=0o700, parents=True, exist_ok=True)
token = config / "zen-token"
try:
    fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd, "w") as file:
        file.write(secrets.token_hex(32) + "\n")
# Flatpak Zen can read Downloads, but not the project directory or the
# sibling scripts of a manifest selected through a file-only portal grant.
try:
    downloads = Path(subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], text=True).strip())
except (OSError, subprocess.SubprocessError):
    downloads = Path.home() / "Downloads"
target = downloads / "Stream-Deck-Zen-Addon"
target.mkdir(mode=0o700, exist_ok=True)
for name in ("manifest.json", "background.js"):
    shutil.copyfile(root / "zen-extension" / name, target / name)
with os.fdopen(os.open(target / "config.js", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
    file.write(f"const DECK_TOKEN = {json.dumps(token.read_text().strip())};\n")
print(target / "manifest.json")
