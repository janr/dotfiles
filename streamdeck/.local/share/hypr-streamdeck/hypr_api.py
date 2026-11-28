"""Use the dispatcher style selected by the active dotfiles profile."""

import os
import platform


def uses_lua():
    api = os.environ.get("HYPR_WORKSPACE_API")
    if api:
        return api == "lua"
    try:
        return platform.freedesktop_os_release().get("ID") == "cachyos"
    except OSError:
        return False
