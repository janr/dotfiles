"""Read Pi extension state and latch unacknowledged completions."""

import json
import os
import re
from collections import Counter, deque
from pathlib import Path

from workspace_apps import foreground_pi


THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


def read_process_state(pid, directory, proc=Path("/proc")):
    try:
        value = json.loads((directory / f"{pid}.json").read_text())
        stat = (proc / str(pid) / "stat").read_text()
        start = stat[stat.rindex(")") + 1:].split()[19]
        if isinstance(value, dict) and value.get("start") == start:
            return value
    except (OSError, ValueError, IndexError):
        pass
    return None


def read_status(pid, directory, proc=Path("/proc")):
    value = read_process_state(pid, directory, proc)
    if value is not None:
        state, run = value.get("state"), value.get("run")
        if state in ("working", "done") and type(run) is int:
            return state, (pid, value["start"], run)
    return None


class PiActivity:
    def __init__(self):
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        self.directory = Path(runtime) / "hypr-streamdeck-pi" if runtime else None
        self.active = None
        self.seen = deque(maxlen=256)
        self.unread_windows = []

    def controls(self, pid):
        value = read_process_state(pid, self.directory) if self.directory is not None else None
        if value is None:
            return None, None, None
        model_id = value.get("modelId")
        level = value.get("thinkingLevel")
        percent = value.get("contextPercent")
        return (model_id if isinstance(model_id, str) and model_id.isprintable() else None,
                level if level in THINKING_LEVELS else None,
                percent if type(percent) is int and 0 <= percent <= 100 else None)

    def states(self, clients, badges, active, acknowledge=False, focused_address=None, *, acknowledge_focus=True):
        # Prefer acknowledging the focused terminal, not its neighbors.
        visiting = acknowledge or (not focused_address and self.active is not None and active != self.active)
        self.active = active
        self.unread_windows.clear()
        if self.directory is None or not self.directory.is_dir():
            return {}
        clients = [w for w in clients if w.get("mapped", True)]
        counts = Counter(w.get("pid") for w in clients)
        states = {}
        for window in clients:
            workspace = window.get("workspace", {}).get("id")
            pid = window.get("pid")
            if badges.get(workspace) != "pi" or counts[pid] != 1 or window.get("class", "").casefold() != "kitty":
                continue
            agent = foreground_pi(pid)
            status = read_status(agent, self.directory) if agent else None
            if status is None:
                continue
            state, token = status
            address = window.get("address") or ""
            if state == "working":
                states[workspace] = "working"
            elif acknowledge_focus and ((focused_address and address == focused_address)
                                        or (workspace == active and visiting)):
                if token not in self.seen:
                    self.seen.append(token)
            elif token not in self.seen:
                states.setdefault(workspace, "done")
                if type(workspace) is int and workspace > 0 and re.fullmatch(r"0x[1-9a-f][0-9a-f]*", address):
                    self.unread_windows.append((workspace, address))
        return states
