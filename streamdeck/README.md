# Stream Deck for Hyprland

See the main [installation guide](../README.md#stream-deck-optional). This is an opt-in Stow package for the MK.2 layout. Start or restart it from a Hyprland terminal with `~/.local/bin/hypr-streamdeck-start`. View logs with `journalctl --user -u hypr-streamdeck -f`, stop it with `systemctl --user stop hypr-streamdeck`, or uninstall the Stow links with `make remove-streamdeck`. The latter leaves the Python environment, local options, and downloaded model on disk.

```text
1   2   3   TERM NEXT   HOLD TALK
4   5   6   SCRT        NEXT MONITOR / BANK
7   8   9   CLIPBOARD   HOLD MOVE
```

- **Workspace grid:** Shows centered app badges or dim Victor Mono Medium numerals on pure black. The active workspace gets a deep-blue glow that fades inward. With multiple displays, the grid follows Hyprland's focused monitor and uses the existing workspace helper. With one display, the monitor key cycles banks that still have windows; tap a grid key to jump to the displayed workspace. It dims when neither action is available.
- **Jump to finished Pi:** Tap Next Monitor to switch monitors or banks immediately. Tap it again within 250 ms to focus a Pi terminal with an unread completion, including on hidden workspaces. If nothing is unread, the second tap does nothing.
- **Hold Move:** Hold the bottom-right key to grab the focused window. While holding it, tap Next Monitor to preview another monitor’s workspace grid without switching focus, then tap a workspace to move the grabbed window there. For a same-monitor move, tap a workspace directly. Release without picking a workspace to cancel.
- **Hold Talk:** In Kitty, hold to record, then release to transcribe offline with CPU `base.en` and paste wherever you started. Plain shells are paste-only; if the same foreground Pi process is still confirmed, it also presses Enter. This replaces the clipboard. Recording cancels at five minutes or on disconnect. A red background pulses while recording and yellow while transcribing. If focus changes, the transcript goes only to the clipboard.
- **Clipboard:** Search recent copies and put one back on the clipboard. The controller keeps up to 100 entries in a private runtime cache, generally cleared on logout. It skips entries marked sensitive if the clipboard tools expose that mark. Unmarked contents may be stored.
- **Pi controls:** When Pi is in the foreground in Kitty, Next Terminal cycles scoped models and Screenshot cycles thinking levels. The keys show the current model and thinking level above their icons. The thinking icon uses the corresponding editor border color from Pi’s dark theme. A clockwise ring around the model icon shows Pi’s estimated context usage. Its fill turns amber above 70% and red above 90%, matching Pi’s footer thresholds. The ring is hidden when Pi cannot estimate usage, such as just after compaction. The model icon reuses that palette for Luna (gray-blue), Terra (blue), Sol (purple), and Astra (red). GPT model labels use only the last dash-separated segment (e.g., `sol`). Other labels use the model ID without the provider prefix and wrap to two lines if needed. Run `/reload` in open Pi sessions to enable live updates. Tap the active workspace key to toggle those two buttons back, or tap again to restore the Pi controls. Leaving Pi restores the normal layout; Clipboard and Hold Move work in both layers.
- **Pi activity:** Run `/reload` in already-open Pi sessions to load the extension. The Pi tile pulses amber while working and glows green when it finishes while you're elsewhere. The Next Monitor key mirrors activity from Pi sessions on other monitors, even on hidden workspaces: amber while any are working, otherwise green for unacknowledged completions. Only local process status is exchanged; the extension does not read prompts or results.

## Local artwork

Obsidian, VS Code, Sublime Merge, Sublime Text, and Chrome use their installed
full-color desktop PNGs. Override them with `obsidian.png`, `vscode.png`,
`sublime-merge.png`, `sublime-text.png`, or `chrome.png` in
`~/.config/hypr-streamdeck/assets/`. If no PNG is found, the key shows its
workspace number.

The package includes the artwork below. To override an icon on one machine, save a transparent PNG with the same filename in `~/.config/hypr-streamdeck/assets/` (or under `$XDG_CONFIG_HOME`).

| Key | Override filename | Artwork source |
| --- | --- | --- |
| Screenshot | `photo-camera.png` | [Flaticon camera, #685655](https://www.flaticon.com/icon/685655) |
| Terminal | `terminals.png` | [Flaticon terminal, #6996035](https://www.flaticon.com/icon/6996035) |
| Hold Talk | `microphone.png` | [Flaticon microphone, #464195](https://www.flaticon.com/icon/464195) |
| Clipboard | `list.png` | [Flaticon checklist, #839860](https://www.flaticon.com/icon/839860) |
| Hold Move | `move-right.png` | [Flaticon move, #10515829](https://www.flaticon.com/icon/10515829) |
| Next Scoped Model | `brain-ai.png` | [Tabler Brain AI (v3.54.0)](https://github.com/tabler/tabler-icons/blob/b017fb60d39cdbbbac76cf318feb8b91cd9452df/icons/outline/brain-ai.svg), MIT |
| Next Thinking Level | `thinking-low.png`, `thinking-medium.png`, `thinking-high.png` | [Tabler thinking icons (v3.52.0)](https://github.com/tabler/tabler-icons/tree/4581ad20d8d13e24f6c3be75caaea1c4ad6c4b35/icons/outline), MIT |
| Pi workspace | `pi.png` | [Pi press kit](https://pi.dev/press-kit); export the SVG to a transparent PNG cropped to the drawing |

Action keys use pure black and muted slate-gray icons, with a darker tint when unavailable. Status colors still appear as needed, and the Pi logo keeps its original colors. Restart with `~/.local/bin/hypr-streamdeck-start` after changing the files.

## Optional browser tab favicons

### Chrome

With the Stream Deck package installed, run `make setup-streamdeck-chrome`
from the dotfiles checkout in a Hyprland terminal. In Chrome 120 or newer, open
`chrome://extensions`, enable **Developer mode**, and use **Load unpacked** to
select the folder containing the printed manifest
(`~/.config/hypr-streamdeck/chrome-addon/` by default). Chrome keeps the
unpacked add-on loaded across restarts.

The add-on sends active tab titles and icon images from Chrome's local favicon
cache to the authenticated controller on this machine. It excludes incognito
windows. A workspace falls back to the Chrome icon when no tab can be matched.

### Zen

With the Stream Deck package installed, run this from the dotfiles checkout
in a Hyprland terminal to prepare the add-on and restart the controller:

```sh
make setup-streamdeck-zen
```

In Zen, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on**, and select the manifest path printed by the setup script. The add-on is temporary and needs reloading after browser restart. The default location is `~/.config/hypr-streamdeck/zen-addon/` (under `$XDG_CONFIG_HOME` if set). For Flatpak Zen, set `STREAMDECK_ZEN_ADDON_DIR` when running Make to an accessible directory, such as `$HOME/.var/app/app.zen_browser.zen/config/streamdeck-zen-addon`. The generated token and add-on copy are per-machine; don't sync them. It sends active normal-window tab titles and favicon references to authenticated loopback; the Deck reads Zen's favicon cache locally and falls back to the Zen logo when uncertain.

If migrating from the standalone trial on this laptop, stop its transient
`hypr-streamdeck` service first. If the Pi extension symlink already points
at the trial, remove just that symlink before Stowing this package. Copy your
trial `assets/*.png` into the local artwork directory if you want the same
icons.

## Tests

```sh
cd streamdeck/.local/share/hypr-streamdeck
~/.local/state/hypr-streamdeck/venv/bin/python -B -m unittest -v
```
