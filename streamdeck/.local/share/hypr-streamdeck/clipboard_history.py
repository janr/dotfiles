"""Session-local clipboard history and a Wayland picker."""

import os
import re
import shutil
import subprocess
from pathlib import Path

TOOLS = ("wl-paste", "cliphist", "wofi", "wl-copy")


def history_env():
    directory = Path(os.environ["XDG_RUNTIME_DIR"]) / "hypr-streamdeck-clipboard"
    directory.mkdir(mode=0o700, exist_ok=True)
    # Ubuntu's cliphist 0.4 honors XDG_CACHE_HOME, not CLIPHIST_DB_PATH.
    return dict(os.environ, XDG_CACHE_HOME=str(directory))


class ClipboardHistory:
    def __init__(self):
        self.watchers = []
        if not all(shutil.which(name) for name in TOOLS) or not os.environ.get("XDG_RUNTIME_DIR"):
            return
        env = history_env()
        try:
            for mime in ("text", "image"):
                self.watchers.append(subprocess.Popen(
                    ["wl-paste", "--type", mime, "--watch", "sh", "-c",
                     'case "$CLIPBOARD_STATE" in sensitive|nil|clear) exit 0;; esac; '
                     'umask 077; exec cliphist -max-items 100 store'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                ))
        except OSError:
            self.close()

    @property
    def available(self):
        return bool(self.watchers) and all(proc.poll() is None for proc in self.watchers)

    def close(self):
        for proc in self.watchers:
            if proc.poll() is None:
                proc.terminate()
        for proc in self.watchers:
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self.watchers.clear()


def pick():
    env = history_env()
    run = dict(env=env, capture_output=True)
    entries = subprocess.run(["cliphist", "list"], **run).stdout
    if not entries:
        subprocess.run(["notify-send", "Clipboard history", "Copy something first."], check=False)
        return
    selected = subprocess.run(["wofi", "--dmenu", "--insensitive", "--prompt", "Clipboard",
                               "--cache-file", "/dev/null"], input=entries, capture_output=True)
    if selected.returncode or not re.match(rb"^\d+\t", selected.stdout):
        return
    decoded = subprocess.run(["cliphist", "decode"], input=selected.stdout, **run)
    if decoded.returncode == 0:
        subprocess.run(["wl-copy"], input=decoded.stdout, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    pick()
