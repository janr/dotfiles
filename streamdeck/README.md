# Stream Deck for Hyprland

See the main [installation guide](../README.md#stream-deck-optional). This is an opt-in Stow package for the MK.2 layout. Start or restart it from a Hyprland terminal with `~/.local/bin/hypr-streamdeck-start`. View logs with `journalctl --user -u hypr-streamdeck -f`, stop it with `systemctl --user stop hypr-streamdeck`, or uninstall the Stow links with `make remove-streamdeck`. The latter leaves the Python environment, local options, and downloaded model on disk.

```text
1   2   3   TERM NEXT   HOLD TALK
4   5   6   SCRT        NEXT MONITOR / BANK
7   8   9   CLIPBOARD   HOLD MOVE
```

- **Workspace grid:** Shows centered app badges or dim Victor Mono Medium numerals on pure black. The active workspace gets a deep-blue glow that fades inward. With multiple displays, the grid follows Hyprland's focused monitor and uses the existing workspace helper. With one display, the monitor key cycles banks that still have windows; tap a grid key to jump to the displayed workspace. It dims when neither action is available.
- **Hold Move:** Hold the bottom-right key, then tap a workspace to move the active window to the exact workspace shown.
- **Hold Talk:** In Kitty, hold to record, then release to transcribe offline with CPU `base.en` and paste wherever you started. Plain shells are paste-only; if the same foreground Pi process is still confirmed, it also presses Enter. This replaces the clipboard. Recording cancels at five minutes or on disconnect. A red background pulses while recording and yellow while transcribing. If focus changes, the transcript goes only to the clipboard.
- **Clipboard:** Search recent copies and put one back on the clipboard. The controller keeps up to 100 entries in a private runtime cache, generally cleared on logout. It skips entries marked sensitive if the clipboard tools expose that mark. Unmarked contents may be stored.
- **Pi activity:** Run `/reload` in already-open Pi sessions to load the extension. The Pi tile pulses amber while working and glows green when it finishes while you're elsewhere. Only local process status is exchanged; the extension does not read prompts or results.

## Local artwork

Built-in icons work out of the box. To reproduce the custom layout, copy your existing overrides to the other machine, or get the artwork from the sources below under their applicable terms. Save the transparent PNGs under these names in `~/.config/hypr-streamdeck/assets/` (or under `$XDG_CONFIG_HOME`).

| Key | Override filename | Artwork source |
| --- | --- | --- |
| Screenshot | `photo-camera.png` | [Flaticon camera, #685655](https://www.flaticon.com/icon/685655) |
| Terminal | `terminals.png` | [Flaticon terminal, #6996035](https://www.flaticon.com/icon/6996035) |
| Hold Talk | `microphone.png` | [Flaticon microphone, #464195](https://www.flaticon.com/icon/464195) |
| Clipboard | `list.png` | [Flaticon checklist, #839860](https://www.flaticon.com/icon/839860) |
| Hold Move | `move-right.png` | [Flaticon move, #10515829](https://www.flaticon.com/icon/10515829) |
| Pi workspace | `pi.png` | [Pi press kit](https://pi.dev/press-kit); export the SVG to a transparent PNG cropped to the drawing |

Action keys use pure black and muted slate-gray icons, with a darker tint when unavailable. Status colors still appear as needed, and the Pi logo keeps its original colors. Restart with `~/.local/bin/hypr-streamdeck-start` after changing the files. Third-party images are not distributed in dotfiles.

## Optional Zen favicons

```sh
python3 ~/.local/share/hypr-streamdeck/setup-zen-favicons.py
~/.local/bin/hypr-streamdeck-start
```

In Zen, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on**, and select the manifest path printed by the setup script. The add-on is temporary and needs reloading after browser restart. Its folder must remain in Downloads for Flatpak Zen to read it. The generated token and add-on copy are per-machine; don't sync them. It sends active normal-window tab titles and favicon references to authenticated loopback; the Deck reads Zen's favicon cache locally and falls back to the Zen logo when uncertain.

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
