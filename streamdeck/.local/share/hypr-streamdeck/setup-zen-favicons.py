#!/usr/bin/env python3
"""Prepare an authenticated local browser add-on."""
import argparse
import json
import os
import secrets
import shutil
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("browser", choices=("zen", "chrome"), nargs="?", default="zen")
browser = parser.parse_args().browser
root = Path(__file__).resolve().parent
config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hypr-streamdeck"
config.mkdir(mode=0o700, parents=True, exist_ok=True)
token = config / f"{browser}-token"
try:
    fd = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd, "w") as file:
        file.write(secrets.token_hex(32) + "\n")
# Use private local config by default. Sandboxed browsers can opt into a
# directory they can read, including the scripts next to the manifest.
override = os.environ.get(f"STREAMDECK_{browser.upper()}_ADDON_DIR")
target = Path(override).expanduser().resolve() if override else config / f"{browser}-addon"
target.mkdir(mode=0o700, parents=True, exist_ok=True)
for name in ("manifest.json", "background.js"):
    shutil.copyfile(root / f"{browser}-extension" / name, target / name)
with os.fdopen(os.open(target / "config.js", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
    file.write(f"const DECK_TOKEN = {json.dumps(token.read_text().strip())};\n")
print(target / "manifest.json")
