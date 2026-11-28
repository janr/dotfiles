"""Pick a stable workspace badge using Hyprland clients and local PTYs."""

from collections import Counter
from pathlib import Path

PRIORITY = {app: rank for rank, app in enumerate(
    ("kitty", "chrome", "zen", "obsidian", "vscode", "sublime-text", "sublime-merge", "slack", "pi"), 1
)}
APP_CLASSES = {
    "kitty": "kitty",
    "zen": "zen",
    "zen-browser": "zen",
    "app.zen_browser.zen": "zen",
    "slack": "slack",
    "com.slack.slack": "slack",
    "obsidian": "obsidian",
    "md.obsidian.obsidian": "obsidian",
    "code": "vscode",
    "code-oss": "vscode",
    "visual-studio-code": "vscode",
    "com.visualstudio.code": "vscode",
    "sublime_merge": "sublime-merge",
    "sublime-merge": "sublime-merge",
    "sublime_text": "sublime-text",
    "sublime-text": "sublime-text",
    "google-chrome": "chrome",
    "com.google.chrome": "chrome",
}


def pi_title(title):
    title = title.strip()
    return title == "π" or title.startswith("π - ")


def foreground_pi(kitty_pid, proc=Path("/proc")):
    """Return a Pi PID only when it is in the foreground group of a PTY."""
    if not isinstance(kitty_pid, int) or kitty_pid <= 0:
        return None
    pending = [kitty_pid]
    seen = set()
    while pending and len(seen) < 256:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        root = proc / str(pid)
        try:
            if pid != kitty_pid:
                stat = (root / "stat").read_text()
                comm_end = stat.rindex(")")
                fields = stat[comm_end + 1:].split()
                comm = stat[stat.index("(") + 1:comm_end]
                # State, PPID, PGRP, session, tty_nr, TPGID follow comm.
                if comm == "pi" and fields[0] != "Z" and fields[4] != "0" and fields[2] == fields[5]:
                    return pid
            children = (root / "task" / str(pid) / "children").read_text().split()
            pending.extend(map(int, children))
        except (OSError, ValueError, IndexError):
            # Processes can exit mid-snapshot; fall back to the title hint.
            continue
    return None


def workspace_badges(clients, workspace_ids):
    windows = [window for window in clients if window.get("mapped", True)]
    kitty_counts = Counter(window.get("pid") for window in windows
                           if window.get("class", "").casefold() == "kitty")
    badges = {}
    for window in windows:
        workspace = window.get("workspace", {}).get("id")
        if workspace not in workspace_ids:
            continue
        app = next((APP_CLASSES[name] for field in ("class", "initialClass")
                    if (name := window.get(field, "").casefold()) in APP_CLASSES), None)
        if app == "kitty":
            pid = window.get("pid")
            # A shared Kitty PID can own windows on different workspaces, so
            # never use its process tree to attribute Pi to a specific window.
            if pi_title(window.get("title", "")) or (kitty_counts[pid] == 1 and foreground_pi(pid)):
                app = "pi"
        if app and PRIORITY[app] > PRIORITY.get(badges.get(workspace), 0):
            badges[workspace] = app
    return badges
