#!/usr/bin/env python3
"""Hyprland layout for a 3×5 Elgato Stream Deck."""

import json
import math
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
from StreamDeck.DeviceManager import DeviceManager
from StreamDeck.ImageHelpers import PILHelper
from StreamDeck.Transport.Transport import TransportError

from clipboard_history import ClipboardHistory
from dictation import Dictation, focused_kitty, load_model, notify, pi_in_terminal, shortcut
from hypr_api import uses_lua
from pi_activity import PiActivity, THINKING_LEVELS
from workspace_apps import workspace_badges
from zen_favicons import BrowserFavicons, render_icon

HOME = Path.home()
ASSETS = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "hypr-streamdeck/assets"
BUNDLED_ASSETS = Path(__file__).with_name("assets")


def asset_path(name):
    override = ASSETS / name
    return override if override.is_file() else BUNDLED_ASSETS / name
WORKSPACES = str(HOME / ".config/hypr/scripts/awesome-workspaces")
SCREENSHOT = str(HOME / ".local/bin/scrt")
WORKSPACE_KEYS = {row * 5 + col: row * 3 + col + 1 for row in range(3) for col in range(3)}
TERMINAL_KEY, SCREENSHOT_KEY, TALK_KEY, NEXT_MONITOR_KEY, CLIPBOARD_KEY, MOVE_KEY = 3, 8, 4, 9, 13, 14
PI_ACTIONS = {
    TERMINAL_KEY: ("CTRL", "p"),
    SCREENSHOT_KEY: ("SHIFT", "Tab"),
}
KEY_BACKGROUND, SILVER = "#000000", "#d4d7de"
ACTION_INK = "#9da5b2"
DISABLED_INK = "#494e57"
# Resolved editor border colors from Pi's built-in dark theme.
THINKING_INK = {
    "off": "#6c767b",
    "minimal": "#68808d",
    "low": "#5489a4",
    "medium": "#6185cc",
    "high": "#9776e5",
    "xhigh": "#de54c1",
    "max": "#fe5462",
}
MODEL_INK = {
    "luna": THINKING_INK["minimal"],
    "terra": THINKING_INK["medium"],
    "sol": THINKING_INK["high"],
    "astra": THINKING_INK["max"],
}
SLOT_STYLE = {
    # (active, occupied): (background, foreground, edge glow)
    (False, False): (KEY_BACKGROUND, "#545963", None),
    (False, True): (KEY_BACKGROUND, SILVER, None),
    (True, False): (KEY_BACKGROUND, "#8d9cb0", "#205ac8"),
    (True, True): (KEY_BACKGROUND, "#e2ebf7", "#2670ff"),
}
NUMBER_FONT = Path(__file__).with_name("assets") / "VictorMono-Medium.ttf"
INTER_FONT = Path("/usr/share/fonts/opentype/inter/InterDisplay-Medium.otf")
FALLBACK_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
PULSE_FRAMES = 10


def pulse_colors(low, high):
    def mix(frame):
        weight = (1 + math.cos(2 * math.pi * frame / PULSE_FRAMES)) / 2
        return tuple(round(a + (b - a) * weight) for a, b in zip(low, high))

    return tuple(mix(frame) for frame in range(PULSE_FRAMES))


REC_PULSE = pulse_colors((26, 20, 23), (56, 28, 34))
TRANSCRIBE_PULSE = pulse_colors((27, 25, 20), (63, 54, 27))
PI_PULSE = pulse_colors((38, 28, 18), (85, 57, 25))
PI_DONE_GLOW = (62, 154, 101)
PI_LOGO_POSITION = (18, 18)
PULSE_STEP = 0.18
MONITOR_DOUBLE_TAP_SECONDS = 0.25


def bank_offset(workspace):
    return ((max(workspace, 1) - 1) // 9) * 9


class BankNavigation:
    active = 1
    monitors = 0
    banks = (0,)
    preview = None
    move_preview = None
    monitor_banks = ()

    @property
    def offset(self):
        if self.move_preview is not None:
            return self.move_preview
        return bank_offset(self.active) if self.preview is None else self.preview

    @property
    def mode(self):
        if self.monitors > 1:
            return "monitor"
        return "bank" if self.monitors == 1 and len(self.banks) > 1 else "disabled"

    def update(self, active, occupied, monitors):
        self.banks = tuple(sorted({0, bank_offset(active)} |
                                  {bank_offset(ws) for ws in occupied if 1 <= ws <= 27}))
        if active != self.active or monitors != 1 or self.preview not in self.banks:
            self.preview = None
        self.active, self.monitors = active, monitors

    def cycle(self):
        if self.mode == "bank":
            self.preview = self.banks[(self.banks.index(self.offset) + 1) % len(self.banks)]

    def update_monitor_banks(self, monitors):
        self.monitor_banks = tuple(sorted({bank_offset(ws) for monitor in monitors
                                           if (ws := monitor.get("activeWorkspace", {}).get("id", 0)) > 0}))
        available = self.monitor_banks if self.monitors > 1 else self.banks
        if self.move_preview not in available:
            self.move_preview = None

    def cycle_move_preview(self):
        banks = self.monitor_banks if self.monitors > 1 else self.banks if self.monitors == 1 else ()
        if self.offset in banks and len(banks) > 1:
            self.move_preview = banks[(banks.index(self.offset) + 1) % len(banks)]


def focused_pi_target():
    terminal = focused_kitty()
    pid = pi_in_terminal(terminal) if terminal is not None else None
    return (terminal, pid) if pid is not None else None


class PiControls:
    target = None
    enabled = False

    def update(self, target):
        if target != self.target:
            self.target = target
            self.enabled = target is not None

    def toggle(self, workspace, active):
        if workspace == active and self.target is not None and focused_pi_target() == self.target:
            self.enabled = not self.enabled
            return True
        return False

    def press(self, key):
        # Consume stale Pi button presses rather than running the normal action.
        if not self.enabled or key not in PI_ACTIONS:
            return False
        terminal, _ = self.target
        if focused_pi_target() == self.target and focused_kitty() == terminal:
            mods, keysym = PI_ACTIONS[key]
            shortcut(terminal, mods, keysym)
        return True


def workspace_states(activity=None, acknowledge_workspace=None, favicons=None, navigation=None, *,
                     all_banks=False, acknowledge_focus=True):
    def query(command):
        return json.loads(subprocess.check_output(["hyprctl", "-j", command], timeout=0.5))

    try:
        active = query("activeworkspace")["id"]
        # The dotfiles assign nine consecutive workspaces to each monitor bank.
        workspaces = query("workspaces")
        occupied = {ws["id"] for ws in workspaces if ws["windows"] > 0}
        monitors = query("monitors") if navigation is not None else []
        if navigation is not None:
            navigation.update(active, occupied, len(monitors))
            navigation.update_monitor_banks(monitors)
        other_monitors = {mon["id"] for mon in monitors if not mon["focused"]} if len(monitors) > 1 else set()
        remote = {ws["id"] for ws in workspaces if ws.get("monitorID") in other_monitors}
        offset = navigation.offset if navigation is not None else bank_offset(active)
        ids = {offset + slot for slot in WORKSPACE_KEYS.values()}
        try:
            clients = query("clients")
            tracked = ids | {active}
            if activity is not None:
                tracked |= occupied if all_banks else remote
            badges = workspace_badges(clients, occupied & tracked)
        except (subprocess.SubprocessError, ValueError, OSError):
            clients, badges = [], {}
        statuses = {}
        if activity is not None:
            focused_address = None
            if badges.get(active) == "pi":
                try:
                    focused_address = query("activewindow").get("address")
                except (subprocess.SubprocessError, ValueError, OSError):
                    pass
            statuses = activity.states(clients, badges, active, acknowledge_workspace == active,
                                       focused_address, acknowledge_focus=acknowledge_focus)
        icons = favicons.match(clients, badges) if favicons is not None else {}
        remote_states = {statuses.get(ws) for ws in remote}
        remote_pi = next((state for state in ("working", "done") if state in remote_states), None)
        tiles = {slot: (offset + slot == active, offset + slot in occupied,
                        badges.get(offset + slot), statuses.get(offset + slot), icons.get(offset + slot))
                 for slot in WORKSPACE_KEYS.values()}
        return tiles, remote_pi
    except (subprocess.SubprocessError, ValueError, KeyError, OSError):
        return None


def has_next_monitor():
    return len(json.loads(subprocess.check_output(["hyprctl", "-j", "monitors"], timeout=0.5))) > 1


def focus_next_monitor():
    if has_next_monitor():
        dispatch_focus("monitor", "+1")


class MonitorTaps:
    first = None

    def pending(self, now):
        return self.first is not None and now - self.first <= MONITOR_DOUBLE_TAP_SECONDS

    def press(self, now):
        if self.pending(now):
            self.first = None
            return True
        self.first = now
        return False


def jump_to_finished_pi(activity):
    # Rescan without acknowledging the window focused by the first tap.
    snapshot = workspace_states(activity, all_banks=True, acknowledge_focus=False)
    if snapshot is None or not activity.unread_windows:
        return False
    _, address = min(activity.unread_windows)
    return dispatch_focus("window", f"address:{address}")


def dispatch_focus(kind, target):
    command = {"monitor": "focusmonitor", "workspace": "workspace", "window": "focuswindow"}[kind]
    return dispatch_workspace_action(command, "focus", kind, target)


def capture_move_window():
    window = json.loads(subprocess.check_output(["hyprctl", "-j", "activewindow"], timeout=0.5))
    address = window.get("address") or ""
    return address if re.fullmatch(r"0x[1-9a-f][0-9a-f]*", address) else None


def move_window(target, address):
    return dispatch_workspace_action("movetoworkspace", "window.move", "workspace", target,
                                     window=f"address:{address}")


def dispatch_workspace_action(legacy, lua, field, target, *, window=None):
    if uses_lua():
        selector = f", window = {json.dumps(window)}" if window else ""
        args = [f"hl.dsp.{lua}({{ {field} = {json.dumps(str(target))}{selector} }})"]
    else:
        args = [legacy, f"{target},{window}" if window else str(target)]
    reply = subprocess.check_output(["hyprctl", "dispatch", *args], text=True, timeout=1)
    if reply.strip() != "ok":
        print(f"{legacy}: {reply.strip()}", flush=True)
        return False
    return True


def native_key(deck, image):
    image = image.resize(deck.key_image_format()["size"], Image.Resampling.LANCZOS)
    return PILHelper.to_native_key_format(deck, image)


@lru_cache(maxsize=8)
def number_font(size):
    for path in (NUMBER_FONT, INTER_FONT, FALLBACK_FONT):
        try:
            return ImageFont.truetype(str(path), size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=1)
def pi_logo():
    try:
        with Image.open(asset_path("pi.png")) as logo:
            return logo.convert("RGBA").resize((35, 35), Image.Resampling.LANCZOS)
    except OSError:
        logo = Image.new("RGBA", (35, 35))
        centered_text(ImageDraw.Draw(logo), "π", 17.5, 17.5, 37, SILVER)
        return logo


def centered_text(draw, text, x, y, size, ink):
    font = number_font(size)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text((x - (left + right) / 2, y - (top + bottom) / 2), text, font=font, fill=ink)


@lru_cache(maxsize=1)
def done_glow_mask():
    # Let the halo reach the side edges but keep the corners dark.
    mask = Image.new("L", (72, 72))
    mask.putdata([
        round(180 * max(0.0, 1 - (math.hypot(x - 35.5, y - 35.5) / 48) ** 2) ** 1.5)
        for y in range(72) for x in range(72)
    ])
    return mask


@lru_cache(maxsize=1)
def pi_glow_mask():
    mask = done_glow_mask()
    # Reserve dark space around the logo so green doesn't tint its soft edges.
    silhouette = Image.new("L", mask.size)
    silhouette.paste(pi_logo().getchannel("A"), PI_LOGO_POSITION)
    clearance = silhouette.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(3))
    clearance = ImageChops.lighter(clearance, silhouette.point(lambda a: 255 if a else 0))
    return ImageChops.multiply(mask, ImageChops.invert(clearance))


@lru_cache(maxsize=1)
def active_edge_mask():
    mask = Image.new("L", (72, 72))
    # Blend both edge fades where they meet instead of picking the nearest
    # edge, which leaves a diagonal crease in each corner.
    fade = [max(0, 1 - min(i, 71 - i) / 20) ** 2 for i in range(72)]
    mask.putdata([
        round(190 * (1 - (1 - horizontal) * (1 - vertical)))
        for vertical in fade for horizontal in fade
    ])
    return mask


DESKTOP_ICONS = {
    "obsidian": ("obsidian", "md.obsidian.Obsidian"),
    "vscode": ("visual-studio-code", "vscode", "code", "com.visualstudio.code", "code-oss"),
    "sublime-merge": ("sublime-merge",),
    "sublime-text": ("sublime-text",),
    "chrome": ("google-chrome", "com.google.Chrome"),
}


@lru_cache(maxsize=len(DESKTOP_ICONS))
def desktop_icon(app):
    data_home = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share")
    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    roots = (data_home, *(Path(root) for root in data_dirs if root),
             data_home / "flatpak/exports/share", Path("/var/lib/flatpak/exports/share"))
    paths = [asset_path(f"{app}.png")]
    for root in roots:
        for name in DESKTOP_ICONS[app]:
            paths.extend(root / f"icons/hicolor/{size}x{size}/apps/{name}.png"
                         for size in (128, 256, 512, 64, 48, 96, 32))
            paths.append(root / f"pixmaps/{name}.png")
    for path in paths:
        try:
            with Image.open(path) as source:
                icon = source.convert("RGBA")
            icon.thumbnail((36, 36), Image.Resampling.LANCZOS)
            return icon
        except OSError:
            continue
    return None


def make_workspace(deck, slot, active, occupied, badge, status, favicon, phase):
    color, ink, edge = SLOT_STYLE[active, occupied]
    if badge == "pi" and status == "working":
        color = PI_PULSE[phase]
    image = Image.new("RGB", (72, 72), color)
    if badge == "pi" and status == "done":
        image.paste(PI_DONE_GLOW, (0, 0, 72, 72), pi_glow_mask())
    if edge:
        image.paste(edge, (0, 0, 72, 72), active_edge_mask())
    draw = ImageDraw.Draw(image)
    if badge is None:
        centered_text(draw, str(slot), 36, 36, 37, ink)
    elif badge in DESKTOP_ICONS:
        icon = (render_icon(*favicon) if favicon else None) or desktop_icon(badge)
        if icon is None:
            centered_text(draw, str(slot), 36, 36, 37, ink)
        else:
            image.paste(icon, ((72 - icon.width) // 2, (72 - icon.height) // 2), icon)
    elif badge == "kitty":
        draw.line([(20, 27), (30, 35), (20, 43)], fill=ink, width=3)
        draw.line((34, 43, 51, 43), fill=ink, width=3)
    else:
        if badge == "pi":
            logo = pi_logo()
            image.paste(logo, PI_LOGO_POSITION, logo)
        elif badge == "zen":
            icon = render_icon(*favicon) if favicon else None
            if icon is not None:
                image.paste(icon, ((72 - icon.width) // 2, (72 - icon.height) // 2), icon)
            else:
                for radius, stroke in ((17, 3), (11, 2), (6, 2)):
                    draw.ellipse((36 - radius, 36 - radius, 36 + radius, 36 + radius),
                                 outline=ink, width=stroke)
        elif badge == "slack":
            # Rotate the capsule-and-dot pair clockwise through Slack's colors.
            capsule, dot = (18, 29, 33, 34), (28, 19, 33, 24)
            for fill in ("#36C5F0", "#2EB67D", "#ECB22E", "#E01E5A"):
                draw.rounded_rectangle(capsule, radius=3, fill=fill)
                draw.rounded_rectangle(dot, radius=3, fill=fill)
                capsule, dot = (
                    (72 - bottom, left, 72 - top, right)
                    for left, top, right, bottom in (capsule, dot)
                )
    return native_key(deck, image)


ACTION_ASSETS = {"camera": "photo-camera.png", "terminal": "terminals.png",
                 "mic": "microphone.png", "clipboard": "list.png", "move": "move-right.png",
                 **{name: f"{name}.png" for name in
                    ("brain-ai", "thinking-low", "thinking-medium", "thinking-high")}}


@lru_cache(maxsize=len(ACTION_ASSETS))
def action_mask(symbol):
    try:
        with Image.open(asset_path(ACTION_ASSETS[symbol])) as source:
            alpha = source.convert("RGBA").getchannel("A")
            if alpha.getbbox():
                alpha = alpha.crop(alpha.getbbox())
                alpha.thumbnail((44, 44), Image.Resampling.LANCZOS)
                return alpha
    except OSError:
        pass
    return None


def thinking_icon(level):
    if level in ("low", "medium", "high"):
        return f"thinking-{level}", level.upper()
    if level in ("off", "minimal"):
        return "thinking-low", {"off": "OFF", "minimal": "MIN"}[level]
    if level in ("xhigh", "max"):
        return "thinking-high", level.upper()
    return "thinking", ""


def model_caption(model_id):
    if not model_id:
        return "MODEL"
    if model_id.lower().startswith("gpt-"):
        return model_id.rsplit("-", 1)[-1] or model_id
    return model_id


def caption_lines(label):
    def fits(line):
        left, _, right, _ = number_font(12).getbbox(line)
        return right - left <= 64

    if fits(label):
        return (label,)
    split = 1
    while split < len(label) and fits(label[:split + 1]):
        split += 1
    # Prefer a model-name separator when both resulting lines fit.
    for i in range(split, 0, -1):
        if label[i - 1] in "-_./ " and fits(label[i:]):
            return label[:i], label[i:]
    first, second = label[:split], label[split:]
    if not fits(second):
        second = second[:split]
        while not fits(second + "…"):
            second = second[:-1]
        second += "…"
    return first, second


CONTEXT_TRACK = "#252c36"
CONTEXT_FILL = "#8ea7bd"
# Pi's dark-theme footer warning and error colors.
CONTEXT_WARNING = "#cd9a22"
CONTEXT_ERROR = "#ea7f81"


def context_fill(percent):
    if percent > 90:
        return CONTEXT_ERROR
    if percent > 70:
        return CONTEXT_WARNING
    return CONTEXT_FILL


def make_icon(deck, symbol, ink=ACTION_INK, background=KEY_BACKGROUND, done_glow=False,
              caption="", icon_ink=None, context_percent=None):
    image = Image.new("RGB", (72, 72), background)
    if done_glow:
        image.paste(PI_DONE_GLOW, (0, 0, 72, 72), done_glow_mask())
    draw = ImageDraw.Draw(image)
    mask = action_mask(symbol) if symbol in ACTION_ASSETS else None
    if mask is not None:
        lines = caption_lines(caption) if caption else ()
        icon_top, icon_bottom = (6 + 12 * len(lines), 70) if lines else (0, 72)
        icon_size = min(44, icon_bottom - icon_top)
        if context_percent is not None:
            diameter = min(46, icon_bottom - icon_top)
            left, top = (72 - diameter) // 2, icon_top
            bounds = (left, top, left + diameter - 1, top + diameter - 1)
            draw.ellipse(bounds, outline=CONTEXT_TRACK, width=3)
            fill = context_fill(context_percent)
            if context_percent == 100:
                draw.ellipse(bounds, outline=fill, width=3)
            elif context_percent > 0:
                draw.arc(bounds, -90, -90 + 3.6 * context_percent, fill=fill, width=3)
            icon_bottom = top + diameter
            icon_size = min(30, diameter - 14)
        if max(mask.size) > icon_size:
            mask = mask.copy()
            mask.thumbnail((icon_size, icon_size), Image.Resampling.LANCZOS)
        x = (72 - mask.width) // 2
        y = (icon_top + icon_bottom - mask.height) // 2
        image.paste(ink if icon_ink is None else icon_ink, (x, y, x + mask.width, y + mask.height), mask)
        for index, line in enumerate(lines):
            centered_text(draw, line, 36, 10 + 12 * index, 12, ink)
    elif symbol == "camera":
        draw.rounded_rectangle((14, 23, 58, 53), radius=5, outline=ink, width=3)
        draw.rectangle((24, 19, 37, 25), fill=ink)
        draw.ellipse((27, 29, 45, 47), outline=ink, width=3)
    elif symbol == "terminal":
        draw.rounded_rectangle((13, 19, 59, 53), radius=5, outline=ink, width=3)
        centered_text(draw, ">_", 36, 35, 22, ink)
    elif symbol == "mic":
        draw.rounded_rectangle((28, 18, 44, 46), radius=8, outline=ink, width=3)
        draw.arc((21, 24, 51, 53), 0, 180, fill=ink, width=3)
    elif symbol == "clipboard":
        draw.rounded_rectangle((20, 19, 52, 56), radius=4, outline=ink, width=3)
        draw.rounded_rectangle((28, 14, 44, 24), radius=3, fill=background, outline=ink, width=3)
        draw.line((28, 34, 44, 34), fill=ink, width=2)
        draw.line((28, 43, 44, 43), fill=ink, width=2)
    elif symbol == "move":
        draw.rectangle((15, 22, 43, 50), outline=ink, width=3)
        draw.line((30, 36, 58, 36), fill=ink, width=3)
        draw.line([(49, 27), (58, 36), (49, 45)], fill=ink, width=3)
    elif symbol == "brain-ai":
        centered_text(draw, "MODEL", 36, 36, 17, ink)
    elif symbol == "thinking" or symbol.startswith("thinking-"):
        centered_text(draw, caption or symbol.removeprefix("thinking-").upper(), 36, 36, 17, ink)
    elif symbol.startswith("bank-"):
        draw.rounded_rectangle((15, 22, 49, 49), radius=4, outline=ink, width=2)
        draw.line((53, 28, 53, 50, 49, 54, 22, 54), fill=ink, width=2)
        centered_text(draw, symbol[5:], 32, 35, 17, ink)
    elif symbol == "monitor":
        draw.rounded_rectangle((17, 21, 53, 46), radius=4, outline=ink, width=3)
        draw.line((35, 46, 35, 52), fill=ink, width=3)
        draw.line((27, 52, 43, 52), fill=ink, width=3)
        draw.line((27, 33, 43, 33), fill=ink, width=3)
        draw.line([(37, 27), (43, 33), (37, 39)], fill=ink, width=3)
    else:
        raise ValueError(f"Unknown icon: {symbol}")
    return native_key(deck, image)


def make_model_key(deck, model_id, context_percent=None):
    caption = model_caption(model_id)
    color = MODEL_INK.get(caption.lower()) if model_id and model_id.lower().startswith("gpt-") else None
    return make_icon(deck, "brain-ai", caption=caption, icon_ink=color, context_percent=context_percent)


def make_thinking_key(deck, level):
    symbol, caption = thinking_icon(level)
    return make_icon(deck, symbol, caption=caption, icon_ink=THINKING_INK.get(level))


def run(deck, stop, model, activity, favicons, clipboard):
    presses = queue.Queue()
    dictation = None
    deck.open()
    try:
        if model is not None:
            dictation = Dictation(model)
        deck.reset()
        deck.set_brightness(45)
        @lru_cache(maxsize=96)
        def workspace_image(slot, state, phase):
            return make_workspace(deck, slot, *state, phase)

        pi_controls = PiControls()
        normal_images = {TERMINAL_KEY: make_icon(deck, "terminal"),
                         SCREENSHOT_KEY: make_icon(deck, "camera")}
        @lru_cache(maxsize=32)
        def model_image(model_id, context_percent):
            return make_model_key(deck, model_id, context_percent)

        thinking_images = {level: make_thinking_key(deck, level) for level in (*THINKING_LEVELS, None)}
        rendered_model = rendered_thinking = None
        model_id = thinking_level = context_percent = None
        deck.set_key_image(CLIPBOARD_KEY, make_icon(deck, "clipboard", ink=ACTION_INK if clipboard.available else DISABLED_INK))
        move_images = {False: make_icon(deck, "move"),
                       True: make_icon(deck, "move", background="#35465a")}
        deck.set_key_image(MOVE_KEY, move_images[False])
        move_held = False
        move_source = displayed_offset = None
        navigation = BankNavigation()
        monitor_images = {
            "disabled": make_icon(deck, "monitor", ink=DISABLED_INK),
            None: make_icon(deck, "monitor"),
            "done": make_icon(deck, "monitor", done_glow=True),
            "working": tuple(make_icon(deck, "monitor", background=color) for color in PI_PULSE),
        }
        @lru_cache(maxsize=8)
        def bank_image(bank):
            return make_icon(deck, f"bank-{bank}")
        talk_images = {
            "idle": make_icon(deck, "mic"),
            "recording": tuple(make_icon(deck, "mic", background=color) for color in REC_PULSE),
            "transcribing": tuple(make_icon(deck, "mic", background=color) for color in TRANSCRIBE_PULSE),
            "unavailable": make_icon(deck, "mic", ink=DISABLED_INK),
        }

        def on_key(_deck, key, down):
            if down or key in (TALK_KEY, MOVE_KEY):
                presses.put((key, down, time.monotonic()))

        deck.set_key_callback(on_key)
        states, rendered = {}, {}
        next_refresh = 0
        acknowledge_workspace = None
        talk_state = monitor_state = remote_pi = None
        monitor_taps = MonitorTaps()
        screenshot = picker = None
        print("Deck ready: workspaces, terminal, scrt and dictation", flush=True)
        while not stop.is_set() and deck.is_open():
            if time.monotonic() >= next_refresh:
                if not deck.connected():
                    break
                snapshot = workspace_states(activity, acknowledge_workspace, favicons, navigation,
                                            acknowledge_focus=not monitor_taps.pending(time.monotonic()))
                if snapshot is not None:
                    states, remote_pi = snapshot
                    displayed_offset = navigation.offset
                    acknowledge_workspace = None
                else:
                    displayed_offset = None
                pi_controls.update(focused_pi_target() if snapshot is not None else None)
                model_id, thinking_level, context_percent = (activity.controls(pi_controls.target[1])
                                                            if pi_controls.target else (None, None, None))
                next_refresh = time.monotonic() + 0.35
            model_state = (pi_controls.enabled, model_id, context_percent) if pi_controls.enabled else (False, None, None)
            if model_state != rendered_model:
                deck.set_key_image(TERMINAL_KEY, model_image(model_id, context_percent) if pi_controls.enabled
                                   else normal_images[TERMINAL_KEY])
                rendered_model = model_state
            thinking_state = (True, thinking_level) if pi_controls.enabled else (False, None)
            if thinking_state != rendered_thinking:
                deck.set_key_image(SCREENSHOT_KEY, thinking_images[thinking_level] if pi_controls.enabled
                                   else normal_images[SCREENSHOT_KEY])
                rendered_thinking = thinking_state
            phase = int(time.monotonic() / PULSE_STEP) % PULSE_FRAMES
            mode = navigation.mode
            bank = navigation.offset // 9 + 1 if mode == "bank" or navigation.move_preview is not None else None
            monitor_frame = phase if remote_pi == "working" else None
            if (mode, bank, remote_pi, monitor_frame) != monitor_state:
                if bank is not None:
                    image = bank_image(bank)
                elif mode == "monitor":
                    image = monitor_images[remote_pi]
                    if monitor_frame is not None:
                        image = image[monitor_frame]
                else:
                    image = monitor_images["disabled"]
                deck.set_key_image(NEXT_MONITOR_KEY, image)
                monitor_state = mode, bank, remote_pi, monitor_frame
            for key, number in WORKSPACE_KEYS.items():
                if number not in states:
                    continue
                state = states[number]
                frame = phase if state[3] == "working" else 0
                if rendered.get(number) != (state, frame):
                    deck.set_key_image(key, workspace_image(number, state, frame))
                    rendered[number] = state, frame
            if dictation is not None:
                dictation.tick()
            state = dictation.state if dictation is not None else "unavailable"
            frame = phase if state in ("recording", "transcribing") else None
            if (state, frame) != talk_state:
                image = talk_images[state] if frame is None else talk_images[state][frame]
                deck.set_key_image(TALK_KEY, image)
                talk_state = state, frame
            try:
                key, down, event_time = presses.get(timeout=0.05)
            except queue.Empty:
                continue
            if stop.is_set() or not deck.is_open():
                break
            try:
                if key == MOVE_KEY:
                    if move_held != down:
                        move_held = down
                        move_source = None
                        navigation.move_preview = None
                        monitor_taps.first = None
                        next_refresh = 0
                        deck.set_key_image(MOVE_KEY, move_images[move_held])
                        if down:
                            move_source = capture_move_window()
                elif key == TALK_KEY:
                    if dictation is not None:
                        dictation.press() if down else dictation.release()
                    elif down:
                        notify("Local Whisper model not available.")
                elif key == NEXT_MONITOR_KEY:
                    if move_held:
                        if move_source is not None:
                            navigation.cycle_move_preview()
                    elif monitor_taps.press(event_time):
                        jump_to_finished_pi(activity)
                    elif navigation.mode == "monitor":
                        focus_next_monitor()
                    else:
                        navigation.cycle()
                    next_refresh = 0
                elif key in WORKSPACE_KEYS and states:
                    slot = WORKSPACE_KEYS[key]
                    target = navigation.offset + slot
                    if move_held:
                        if move_source is not None and displayed_offset == navigation.offset and navigation.monitors:
                            move_window(target, move_source)
                    elif pi_controls.toggle(target, navigation.active):
                        continue
                    elif navigation.monitors > 1:
                        subprocess.run([WORKSPACES, "switch", str(slot)], check=True, timeout=3)
                        acknowledge_workspace = target
                    elif navigation.monitors == 1 and dispatch_focus("workspace", target):
                        acknowledge_workspace = target
                    next_refresh = 0
                elif key == CLIPBOARD_KEY and clipboard.available and (picker is None or picker.poll() is not None):
                    picker = subprocess.Popen([sys.executable, str(Path(__file__).with_name("clipboard_history.py"))])
                elif pi_controls.press(key):
                    pass
                elif key == TERMINAL_KEY:
                    subprocess.Popen([WORKSPACES, "open-terminal-first-empty", "kitty"])
                elif key == SCREENSHOT_KEY and (screenshot is None or screenshot.poll() is not None):
                    screenshot = subprocess.Popen([SCREENSHOT])
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                print(f"Button {key + 1}: {exc}", flush=True)
    finally:
        try:
            if dictation is not None:
                dictation.close()
        finally:
            try:
                if deck.is_open() and deck.connected():
                    deck.reset()
            finally:
                deck.close()


def main():
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    manager = DeviceManager()
    try:
        model = load_model()
        print("Offline Whisper base.en ready", flush=True)
    except Exception as exc:
        print(f"Local dictation unavailable: {exc}", flush=True)
        model = None
    activity = PiActivity()
    favicons = BrowserFavicons()
    favicons.start()
    clipboard = ClipboardHistory()
    try:
        while not stop.is_set():
            try:
                deck = next((d for d in manager.enumerate() if d.key_layout() == (3, 5)), None)
                if deck is not None:
                    run(deck, stop, model, activity, favicons, clipboard)
            except TransportError as exc:
                print(f"Deck connection lost: {exc}", flush=True)
            stop.wait(2)
    finally:
        clipboard.close()
        favicons.close()


if __name__ == "__main__":
    main()
