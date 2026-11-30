import http.client
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deck
import dictation
from pi_activity import PiActivity, read_process_state, read_status
from workspace_apps import foreground_pi, workspace_badges
from zen_favicons import BrowserFavicons, match_windows, render_icon


class DeckTests(unittest.TestCase):
    @patch("deck.subprocess.check_output")
    def test_occupancy_in_focused_bank(self, query):
        query.side_effect = [json.dumps({"id": 10}), json.dumps([
            {"id": 1, "windows": 1}, {"id": 10, "windows": 0}, {"id": 11, "windows": 1},
        ]), json.dumps([{"workspace": {"id": 11}, "class": "Slack"}])]
        states, remote_pi = deck.workspace_states()
        self.assertIsNone(remote_pi)
        self.assertEqual(states[1], (True, False, None, None, None))
        self.assertEqual(states[2], (False, True, "slack", None, None))
        self.assertEqual(states[3], (False, False, None, None, None))

    def test_desktop_apps_get_workspace_badges(self):
        classes = ["md.obsidian.Obsidian", "Code", "sublime_merge", "sublime_text", "google-chrome"]
        clients = [{"workspace": {"id": ws}, "class": "unrecognized", "initialClass": cls}
                   for ws, cls in enumerate(classes, 1)]
        self.assertEqual(workspace_badges(clients, set(range(1, 6))),
                         dict(enumerate(deck.DESKTOP_ICONS, 1)))
        clients.append({"workspace": {"id": 1}, "class": "kitty", "title": "π - Pi"})
        self.assertEqual(workspace_badges(clients, {1}), {1: "pi"})

    def test_desktop_icon_uses_full_color_png_and_local_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            installed = root / "icons/hicolor/128x128/apps/sublime-merge.png"
            installed.parent.mkdir(parents=True)
            deck.Image.new("RGBA", (80, 40), (11, 123, 234, 255)).save(installed)
            deck.desktop_icon.cache_clear()
            try:
                with patch.dict("os.environ", {"XDG_DATA_HOME": tmp}), \
                     patch.object(deck, "ASSETS", root / "overrides"), \
                     patch("deck.native_key", side_effect=lambda _, image: image):
                    image = deck.make_workspace(None, 1, False, True, "sublime-merge", None, None, 0)
                    self.assertEqual(image.getpixel((36, 36)), (11, 123, 234))
                    self.assertEqual(image.getpixel((36, 23)), (0, 0, 0))
                    deck.ASSETS.mkdir()
                    deck.Image.new("RGBA", (36, 36), (235, 12, 134, 255)).save(
                        deck.ASSETS / "sublime-merge.png")
                    deck.desktop_icon.cache_clear()
                    self.assertEqual(deck.desktop_icon("sublime-merge").getpixel((18, 18)),
                                     (235, 12, 134, 255))
            finally:
                deck.desktop_icon.cache_clear()

    def test_slack_badge_keeps_brand_colors_on_active_and_inactive_keys(self):
        with patch("deck.native_key", side_effect=lambda _, image: image):
            for active in (False, True):
                image = deck.make_workspace(None, 2, active, True, "slack", None, None, 0)
                self.assertEqual(
                    [image.getpixel(p) for p in ((25, 31), (41, 25), (47, 41), (31, 47))],
                    [(54, 197, 240), (46, 182, 125), (236, 178, 46), (224, 30, 90)],
                )

    def test_bank_navigation_only_with_one_monitor_and_surviving_windows(self):
        nav = deck.BankNavigation()
        nav.update(3, {3, 12, 21}, 3)
        self.assertEqual(nav.mode, "monitor")
        nav.cycle()
        self.assertEqual(nav.offset, 0)
        nav.update(3, {3, 12, 21}, 1)
        self.assertEqual(nav.mode, "bank")
        nav.cycle()
        self.assertEqual(nav.offset + 3, 12)
        nav.update(3, {3, 12, 21}, 1)
        self.assertEqual(nav.offset, 9)
        nav.cycle()
        self.assertEqual(nav.offset + 3, 21)
        nav.cycle()
        self.assertEqual(nav.offset, 0)
        nav.update(12, {3, 12}, 1)
        self.assertEqual(nav.offset, 9)
        nav.cycle()
        self.assertEqual(nav.offset, 0)
        nav.update(12, {3, 12}, 2)
        self.assertEqual((nav.mode, nav.offset), ("monitor", 9))
        nav.update(3, {3}, 1)
        self.assertEqual((nav.mode, nav.offset), ("disabled", 0))

    def test_move_preview_cycles_monitor_banks_without_changing_active_workspace(self):
        nav = deck.BankNavigation()
        nav.update(12, {12}, 3)
        monitors = [{"activeWorkspace": {"id": ws}} for ws in (23, 12, 4)]
        nav.update_monitor_banks(monitors)
        for offset in (18, 0, 9, 18):
            nav.cycle_move_preview()
            self.assertEqual((nav.active, nav.offset), (12, offset))
        nav.update(12, {12}, 2)
        nav.update_monitor_banks(monitors[1:])
        self.assertEqual(nav.offset, 9)  # Previewed monitor disconnected.
        nav.cycle_move_preview()
        self.assertEqual(nav.offset, 0)
        nav.move_preview = None  # Release without dropping.
        self.assertEqual(nav.offset, 9)

    @patch("deck.subprocess.check_output", side_effect=['{"address":"0xabc"}', '{}'])
    def test_capture_move_window_requires_a_focused_window(self, _invoke):
        self.assertEqual(deck.capture_move_window(), "0xabc")
        self.assertIsNone(deck.capture_move_window())

    @patch("deck.subprocess.check_output", return_value="ok\n")
    def test_focus_exact_workspace_id(self, invoke):
        for api, args in (("legacy", ["workspace", "12"]),
                          ("lua", ['hl.dsp.focus({ workspace = "12" })'])):
            with self.subTest(api=api), patch.dict("os.environ", {"HYPR_WORKSPACE_API": api}):
                self.assertTrue(deck.dispatch_focus("workspace", 12))
                invoke.assert_called_with(["hyprctl", "dispatch", *args], text=True, timeout=1)

    @patch("deck.subprocess.check_output", return_value="ok\n")
    def test_move_dispatch_uses_exact_workspace_in_previewed_bank(self, invoke):
        nav = deck.BankNavigation()
        nav.update(3, {3, 12}, 1)
        nav.cycle()
        for api, args in (("legacy", ["movetoworkspace", "12,address:0xabc"]),
                          ("lua", ['hl.dsp.window.move({ workspace = "12", window = "address:0xabc" })'])):
            with self.subTest(api=api), patch.dict("os.environ", {"HYPR_WORKSPACE_API": api}):
                self.assertTrue(deck.move_window(nav.offset + 3, "0xabc"))
                invoke.assert_called_with(["hyprctl", "dispatch", *args], text=True, timeout=1)

    @patch("dictation.subprocess.check_output", return_value="ok\n")
    def test_lua_dictation_shortcut_targets_original_window(self, invoke):
        with patch.dict("os.environ", {"HYPR_WORKSPACE_API": "lua"}):
            self.assertTrue(dictation.shortcut(("0xabc", 123), "", "Return"))
        invoke.assert_called_once_with(
            ["hyprctl", "dispatch", 'hl.dsp.send_shortcut({ mods = "", key = "Return", window = "address:0xabc" })'],
            text=True, timeout=2,
        )

    @patch("deck.focused_pi_target")
    def test_pi_controls_toggle_only_on_active_workspace_and_reset_on_focus_change(self, focus):
        target = (("0xabc", 123), 456)
        focus.return_value = target
        controls = deck.PiControls()
        controls.update(target)
        self.assertTrue(controls.enabled)
        self.assertFalse(controls.toggle(3, 12))  # Same slot in a previewed bank.
        self.assertTrue(controls.toggle(12, 12))
        controls.update(target)
        self.assertFalse(controls.enabled)
        self.assertTrue(controls.toggle(12, 12))
        self.assertTrue(controls.enabled)
        self.assertTrue(controls.toggle(12, 12))
        controls.update(None)
        self.assertFalse(controls.enabled)
        self.assertFalse(controls.toggle(12, 12))
        controls.update(target)
        self.assertTrue(controls.enabled)

    @patch("deck.shortcut")
    @patch("deck.focused_kitty")
    @patch("deck.focused_pi_target")
    def test_pi_buttons_only_dispatch_to_the_same_focused_pi(self, focus, kitty, shortcut):
        terminal = ("0xabc", 123)
        target = (terminal, 456)
        focus.return_value = target
        kitty.return_value = terminal
        controls = deck.PiControls()
        self.assertFalse(controls.press(deck.TERMINAL_KEY))
        controls.update(target)
        for key, mods, keysym in ((deck.TERMINAL_KEY, "CTRL", "p"),
                                  (deck.SCREENSHOT_KEY, "SHIFT", "Tab")):
            self.assertTrue(controls.press(key))
            shortcut.assert_called_once_with(terminal, mods, keysym)
            shortcut.reset_mock()
        self.assertFalse(controls.press(deck.CLIPBOARD_KEY))
        kitty.return_value = ("0xdef", 234)
        self.assertTrue(controls.press(deck.TERMINAL_KEY))
        focus.return_value = (terminal, 789)
        kitty.return_value = terminal
        self.assertTrue(controls.press(deck.SCREENSHOT_KEY))
        shortcut.assert_not_called()

    def test_pi_controls_use_current_process_status_including_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = root / "proc"
            (proc / "123").mkdir(parents=True)
            (proc / "123/stat").write_text("123 (pi) " + "0 " * 19 + "42")
            status = root / "123.json"
            activity = PiActivity()
            activity.directory = root
            value = {"start": "42", "state": "idle", "run": 7, "modelId": "gpt-6.1-sol"}
            with patch("pi_activity.read_process_state",
                       side_effect=lambda pid, directory, _proc=None: read_process_state(pid, directory, proc)):
                for level, expected in (("low", "low"), ("high", "high"), ("invalid", None)):
                    status.write_text(json.dumps(dict(value, thinkingLevel=level)))
                    self.assertEqual(activity.controls(123), ("gpt-6.1-sol", expected, None))
                    self.assertIsNone(read_status(123, root))
                for percent, expected in ((0, 0), (36, 36), (100, 100), (101, None), (True, None)):
                    status.write_text(json.dumps(dict(value, contextPercent=percent)))
                    self.assertEqual(activity.controls(123)[2], expected)
                status.write_text(json.dumps(dict(value, state="done", thinkingLevel="medium", modelId="gpt-6-luna")))
                self.assertEqual(activity.controls(123), ("gpt-6-luna", "medium", None))
                self.assertEqual(read_status(123, root), ("done", (123, "42", 7)))
                status.write_text(json.dumps(dict(value, start="41")))
                self.assertEqual(activity.controls(123), (None, None, None))

    def test_model_caption_uses_last_gpt_segment(self):
        for name in ("sol", "astra", "luna", "terra"):
            self.assertEqual(deck.model_caption(f"gpt-6.1-{name}"), name)
        self.assertEqual(deck.model_caption("claude-sonnet-4"), "claude-sonnet-4")
        self.assertEqual(deck.model_caption(None), "MODEL")

    def test_model_key_uses_palette_in_scoped_model_order(self):
        with patch("deck.make_icon") as icon:
            for name, shade in (("luna", "minimal"), ("terra", "medium"),
                                ("sol", "high"), ("astra", "max")):
                deck.make_model_key(None, f"gpt-6.2-{name}")
                icon.assert_called_with(None, "brain-ai", caption=name, icon_ink=deck.THINKING_INK[shade],
                                        context_percent=None)
            deck.make_model_key(None, "gpt-6.2-other", 35)
            icon.assert_called_with(None, "brain-ai", caption="other", icon_ink=None, context_percent=35)
            deck.make_model_key(None, "luna")
            icon.assert_called_with(None, "brain-ai", caption="luna", icon_ink=None, context_percent=None)

    def test_model_context_ring_fills_clockwise_and_keeps_caption(self):
        with patch("deck.native_key", side_effect=lambda _, image: image):
            unknown, empty, quarter, full = [deck.make_model_key(None, "gpt-6.2-sol", percent)
                                             for percent in (None, 0, 25, 100)]
            track = tuple(bytes.fromhex(deck.CONTEXT_TRACK[1:]))
            fill = tuple(bytes.fromhex(deck.CONTEXT_FILL[1:]))
            self.assertEqual(unknown.getpixel((35, 18)), (0, 0, 0))
            self.assertEqual(empty.getpixel((35, 18)), track)
            self.assertEqual(quarter.getpixel((36, 18)), fill)
            self.assertEqual(quarter.getpixel((13, 40)), track)
            self.assertEqual(full.getpixel((13, 40)), tuple(bytes.fromhex(deck.CONTEXT_ERROR[1:])))
            self.assertEqual(unknown.crop((0, 0, 72, 17)).tobytes(), quarter.crop((0, 0, 72, 17)).tobytes())

    def test_model_context_ring_uses_pi_footer_thresholds(self):
        with patch("deck.native_key", side_effect=lambda _, image: image):
            for percent, color in ((70, deck.CONTEXT_FILL), (71, deck.CONTEXT_WARNING),
                                   (90, deck.CONTEXT_WARNING), (91, deck.CONTEXT_ERROR)):
                with self.subTest(percent=percent):
                    image = deck.make_model_key(None, "gpt-6.2-sol", percent)
                    self.assertEqual(image.getpixel((36, 18)), tuple(bytes.fromhex(color[1:])))

    def test_pi_caption_keeps_model_id_when_it_fits(self):
        self.assertEqual(deck.caption_lines("MODEL"), ("MODEL",))
        model = deck.model_caption("claude-sonnet")
        lines = deck.caption_lines(model)
        self.assertEqual(len(lines), 2)
        self.assertEqual("".join(lines), model)
        long_lines = deck.caption_lines("model-name-with-a-much-longer-version-tag")
        self.assertEqual(len(long_lines), 2)
        self.assertTrue(long_lines[-1].endswith("…"))
        with patch("deck.native_key", side_effect=lambda _, image: image):
            image = deck.make_icon(None, "brain-ai", caption=model)
            for top, bottom in ((4, 16), (16, 28), (30, 70)):
                self.assertIsNotNone(image.crop((0, top, 72, bottom)).getbbox())

    def test_thinking_artwork_matches_level(self):
        with patch("deck.native_key", side_effect=lambda _, image: image):
            images = []
            for level in ("low", "medium", "high"):
                symbol, caption = deck.thinking_icon(level)
                self.assertEqual((symbol, caption), (f"thinking-{level}", level.upper()))
                self.assertIsNotNone(deck.action_mask(symbol))
                image = deck.make_icon(None, symbol, caption=caption)
                self.assertIsNotNone(image.crop((0, 4, 72, 16)).getbbox())
                self.assertIsNotNone(image.crop((0, 18, 72, 70)).getbbox())
                images.append(image.tobytes())
            self.assertEqual(len(set(images)), 3)
            self.assertIsNotNone(deck.action_mask("brain-ai"))
            self.assertEqual(deck.thinking_icon("off"), ("thinking-low", "OFF"))
            self.assertEqual(deck.thinking_icon("max"), ("thinking-high", "MAX"))
            self.assertEqual(deck.thinking_icon(None), ("thinking", ""))

    def test_thinking_icon_uses_pi_colors_without_tinting_the_label(self):
        self.assertEqual(set(deck.THINKING_INK), set(deck.THINKING_LEVELS))
        with patch("deck.native_key", side_effect=lambda _, image: image):
            for level, color in deck.THINKING_INK.items():
                with self.subTest(level=level):
                    image = deck.make_thinking_key(None, level)
                    symbol, caption = deck.thinking_icon(level)
                    neutral = deck.make_icon(None, symbol, caption=caption)
                    self.assertEqual(image.crop((0, 0, 72, 18)).tobytes(),
                                     neutral.crop((0, 0, 72, 18)).tobytes())
                    rgb = tuple(bytes.fromhex(color[1:]))
                    colors = image.crop((0, 18, 72, 72)).getcolors(72 * 54)
                    self.assertIn(rgb, {pixel for _, pixel in colors})

    def test_builtin_action_icons_work_without_downloads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(deck, "ASSETS", Path(tmp)), \
             patch.object(deck, "BUNDLED_ASSETS", Path(tmp)), \
             patch("deck.native_key", side_effect=lambda _, image: image):
            deck.action_mask.cache_clear()
            deck.pi_logo.cache_clear()
            try:
                for symbol in (*deck.ACTION_ASSETS, "thinking"):
                    image = deck.make_icon(None, symbol)
                    self.assertGreater(len(image.getcolors()), 1)
                self.assertIsNotNone(deck.pi_logo().getbbox())
            finally:
                deck.action_mask.cache_clear()
                deck.pi_logo.cache_clear()

    def test_zen_favicon_matches_unique_window_titles_only(self):
        windows = [
            {"class": "app.zen_browser.zen", "title": "First — Zen Browser", "workspace": {"id": 1}},
            {"class": "zen", "title": "Second — Zen Browser", "workspace": {"id": 2}},
        ]
        tabs = [("First", "https://first.test/icon"), ("Second", "https://second.test/icon")]
        self.assertEqual(match_windows(windows, tabs, {1, 2}), {1: tabs[0][1], 2: tabs[1][1]})
        self.assertEqual(match_windows(windows, tabs + [("First", "")], {1, 2}), {2: tabs[1][1]})

    def test_browser_bridge_keeps_chrome_and_zen_updates_separate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"XDG_CONFIG_HOME": tmp}), \
             patch("zen_favicons.PORT", 0):
            config = Path(tmp) / "hypr-streamdeck"
            config.mkdir()
            tokens = {"chrome": "a" * 64, "zen": "b" * 64}
            for browser, token in tokens.items():
                (config / f"{browser}-token").write_text(token)
            bridge = BrowserFavicons()
            bridge.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", bridge.server.server_port)
                def post(browser, token, icon):
                    conn.request("POST", f"/{browser}-favicons", json.dumps([{"title": "Same tab", "icon": icon}]),
                                 {"Authorization": f"Bearer {token}"})
                    response = conn.getresponse()
                    response.read()
                    return response.status

                chrome_icon = "data:image/png;base64,Y2hyb21l"
                zen_icon = "https://example.test/zen.png"
                self.assertEqual(post("chrome", tokens["zen"], chrome_icon), 403)
                self.assertEqual(post("chrome", tokens["chrome"], zen_icon), 400)
                self.assertEqual(post("chrome", tokens["chrome"], chrome_icon), 204)
                self.assertEqual(post("zen", tokens["zen"], zen_icon), 204)
                windows = [
                    {"class": "google-chrome", "title": "Same tab - Google Chrome", "workspace": {"id": 1}},
                    {"class": "zen", "title": "Same tab — Zen Browser", "workspace": {"id": 2}},
                ]
                badges = {1: "chrome", 2: "zen"}
                self.assertEqual({ws: ref[0] for ws, ref in bridge.match(windows, badges).items()},
                                 {1: chrome_icon, 2: zen_icon})
                self.assertEqual(set(bridge.match(windows + [windows[0]], badges)), {2})
            finally:
                bridge.close()

    def test_zen_renders_inline_svg_and_ignores_non_image_urls(self):
        icon = render_icon('data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" '
                           'width="16" height="16"><rect width="16" height="16" fill="red"/></svg>', 0)
        self.assertEqual(icon.getpixel((18, 18)), (255, 0, 0, 255))
        self.assertIsNone(render_icon("file:///etc/passwd", 0))

    @patch("pi_activity.foreground_pi", return_value=123)
    @patch("pi_activity.read_status")
    def test_pi_activity_latches_until_workspace_visit(self, read, _probe):
        with tempfile.TemporaryDirectory() as tmp:
            activity = PiActivity()
            activity.directory = Path(tmp)
            clients = [{"class": "kitty", "pid": 9, "address": "0xabc", "workspace": {"id": 3}}]
            badges = {3: "pi"}
            read.return_value = "working", (123, "100", 1)
            self.assertEqual(activity.states(clients, badges, 1), {3: "working"})
            read.return_value = "done", (123, "100", 1)
            self.assertEqual(activity.states(clients, badges, 1), {3: "done"})
            self.assertEqual(activity.states(clients, badges, 3), {})
            self.assertEqual(activity.states(clients, badges, 1), {})
            read.return_value = "done", (123, "100", 2)
            self.assertEqual(activity.states(clients, badges, 1), {3: "done"})
            activity.states(clients, badges, 3, focused_address="0xabc")
            read.return_value = "done", (123, "100", 3)
            self.assertEqual(activity.states(clients, badges, 3, focused_address="0xabc"), {})
            self.assertEqual(activity.states(clients, badges, 1), {})
            # Completion in an unfocused terminal on the same workspace is still new.
            activity.states(clients, badges, 3, focused_address="0xdef")
            read.return_value = "done", (123, "100", 4)
            self.assertEqual(activity.states(clients, badges, 3, focused_address="0xdef"), {3: "done"})

    @patch("pi_activity.foreground_pi", side_effect=lambda pid: pid + 100)
    @patch("pi_activity.read_status")
    @patch("deck.subprocess.check_output")
    def test_next_monitor_tracks_hidden_pi_workspaces(self, query, read, _probe):
        response = {
            "activeworkspace": {"id": 1},
            "activewindow": {"address": "0x9"},
            "monitors": [{"id": 0, "focused": True, "activeWorkspace": {"id": 1}},
                         {"id": 1, "focused": False, "activeWorkspace": {"id": 10}}],
            "workspaces": [{"id": ws, "monitorID": monitor, "windows": 1}
                           for ws, monitor in ((1, 0), (10, 1), (11, 1), (12, 1))],
            "clients": [{"class": "kitty", "title": "π - Pi", "pid": ws,
                         "address": f"0x{ws}", "workspace": {"id": ws}} for ws in (1, 11, 12)],
        }
        query.side_effect = lambda args, **_: json.dumps(response[args[-1]])
        pi_states = {101: "working", 111: "done", 112: "working"}
        read.side_effect = lambda pid, _: (pi_states[pid], (pid, "100", 1)) if pid in pi_states else None
        with tempfile.TemporaryDirectory() as tmp:
            activity = PiActivity()
            activity.directory = Path(tmp)
            navigation = deck.BankNavigation()

            def snapshot():
                return deck.workspace_states(activity, navigation=navigation)

            tiles, remote_pi = snapshot()
            self.assertEqual(remote_pi, "working")
            self.assertEqual(tiles[1][3], "working")
            del pi_states[112]
            self.assertEqual(snapshot()[1], "done")
            # Focusing the other monitor hides its notification without
            # acknowledging the hidden completion.
            del pi_states[101]
            response["monitors"][0]["focused"] = False
            response["monitors"][1]["focused"] = True
            response["activeworkspace"]["id"] = 10
            tiles, remote_pi = snapshot()
            self.assertIsNone(remote_pi)
            self.assertEqual(tiles[2][3], "done")
            response["activeworkspace"]["id"] = 11
            response["activewindow"]["address"] = "0x11"
            self.assertIsNone(snapshot()[0][2][3])
            response["monitors"][0]["focused"] = True
            response["monitors"][1]["focused"] = False
            response["activeworkspace"]["id"] = 1
            self.assertIsNone(snapshot()[1])
            response["monitors"].pop()
            pi_states[112] = "working"
            self.assertIsNone(snapshot()[1])

    def test_monitor_double_tap_pairs_presses_without_delaying_navigation(self):
        taps = deck.MonitorTaps()
        self.assertFalse(taps.press(10.0))  # Normal navigation on the first press.
        self.assertTrue(taps.pending(10.125))
        self.assertTrue(taps.press(10.25))
        self.assertFalse(taps.pending(10.25))
        self.assertFalse(taps.press(10.375))
        self.assertFalse(taps.pending(10.75))
        self.assertFalse(taps.press(10.75))  # Too late to count as a second tap.

    @patch("pi_activity.foreground_pi", side_effect=lambda pid: pid + 100)
    @patch("pi_activity.read_status")
    @patch("deck.subprocess.check_output")
    def test_jump_to_finished_pi_focuses_unread_windows_on_hidden_workspace(self, query, read, _probe):
        response = {
            "activeworkspace": {"id": 1},
            "activewindow": {"address": "0x9"},
            "workspaces": [{"id": 1, "windows": 1}, {"id": 12, "windows": 3}],
            "clients": [{"class": "kitty", "title": "π - Pi", "pid": pid,
                         "address": f"0x{pid}", "workspace": {"id": 12}} for pid in (20, 21, 22)],
        }
        dispatches = []

        def invoke(args, **_):
            if args[1] == "dispatch":
                dispatches.append(args[2:])
                response["activeworkspace"]["id"] = 12
                response["activewindow"]["address"] = args[-1].removeprefix("address:")
                return "ok\n"
            return json.dumps(response[args[-1]])

        query.side_effect = invoke
        read.side_effect = lambda pid, _: ("working" if pid == 120 else "done", (pid, "100", 1))
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"HYPR_WORKSPACE_API": "legacy"}):
            activity = PiActivity()
            activity.directory = Path(tmp)
            self.assertTrue(deck.jump_to_finished_pi(activity))
            deck.workspace_states(activity)  # Acknowledge the first jump normally.
            # The next first tap lands on the second unread Pi. It must remain
            # eligible for the jump until the tap window has closed.
            response["activewindow"]["address"] = "0x22"
            deck.workspace_states(activity, acknowledge_focus=False)
            self.assertTrue(deck.jump_to_finished_pi(activity))
            deck.workspace_states(activity)
            self.assertFalse(deck.jump_to_finished_pi(activity))
        self.assertEqual(dispatches, [["focuswindow", "address:0x21"], ["focuswindow", "address:0x22"]])

    @patch("deck.subprocess.check_output", return_value="ok\n")
    def test_jump_supports_hyprland_lua_focus(self, invoke):
        with patch.dict("os.environ", {"HYPR_WORKSPACE_API": "lua"}):
            self.assertTrue(deck.dispatch_focus("window", "address:0xabc"))
        invoke.assert_called_once_with(
            ["hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0xabc" })'], text=True, timeout=1,
        )

    @patch("deck.subprocess.check_output")
    def test_next_monitor_dispatch_and_single_monitor_noop(self, invoke):
        invoke.return_value = '[{"name": "eDP-1", "focused": true}]'
        deck.focus_next_monitor()
        invoke.assert_called_once_with(["hyprctl", "-j", "monitors"], timeout=0.5)
        for api, expected in (("lua", ['hl.dsp.focus({ monitor = "+1" })']),
                              ("legacy", ["focusmonitor", "+1"])):
            with self.subTest(api=api), patch.dict("os.environ", {"HYPR_WORKSPACE_API": api}):
                invoke.side_effect = ['[{"name": "eDP-1"}, {"name": "DP-1"}]', "ok\n"]
                deck.focus_next_monitor()
                invoke.assert_called_with(["hyprctl", "dispatch", *expected], text=True, timeout=1)

    @patch("workspace_apps.foreground_pi", return_value=True)
    def test_shared_kitty_pid_does_not_spill_pi_badge_to_other_workspace(self, probe):
        badges = workspace_badges([
            {"workspace": {"id": 1}, "class": "kitty", "pid": 9, "title": "π - testing"},
            {"workspace": {"id": 2}, "class": "kitty", "pid": 9, "title": "shell"},
        ], {1, 2})
        self.assertEqual(badges, {1: "pi", 2: "kitty"})
        probe.assert_not_called()

    def test_pi_probe_checks_foreground_group(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            parent = proc / "100/task/100"
            parent.mkdir(parents=True)
            (parent / "children").write_text("200")
            child = proc / "200"
            child.mkdir()
            stat = child / "stat"
            stat.write_text("200 (pi) S 100 200 100 1 200\n")
            self.assertTrue(foreground_pi(100, proc))
            stat.write_text("200 (pi) S 100 200 100 1 100\n")
            self.assertFalse(foreground_pi(100, proc))

    @patch("dictation.subprocess.check_output", return_value="ok\n")
    @patch("dictation.subprocess.run")
    @patch("dictation.focused_kitty", return_value=("0xabc", 123))
    def test_paste_only_to_original_terminal(self, focus, copy, dispatch):
        text = "Some test words."
        with patch.dict("os.environ", {"HYPR_WORKSPACE_API": "legacy"}):
            dictation.paste_or_copy(text, ("0xabc", 123))
        self.assertEqual(copy.call_args.kwargs["input"], text)
        self.assertEqual(dispatch.call_args.args[0][-1], "CTRL SHIFT,V,address:0xabc")
        dispatch.reset_mock()
        focus.return_value = ("0xdef", 456)
        with patch("dictation.notify") as notify:
            dictation.paste_or_copy(text, ("0xabc", 123))
        dispatch.assert_not_called()
        notify.assert_called_once()

    @patch("dictation.time.sleep")
    @patch("dictation.subprocess.run")
    @patch("dictation.shortcut", return_value=True)
    @patch("dictation.focused_kitty", return_value=("0xabc", 123))
    @patch("dictation.pi_in_terminal", return_value=456)
    def test_submit_after_paste_only_in_same_pi_process(self, pi, focus, shortcut, _copy, _sleep):
        target = ("0xabc", 123)
        dictation.paste_or_copy("Prompt.", target, pi_pid=456)
        self.assertEqual([c.args for c in shortcut.call_args_list], [
            (target, "CTRL SHIFT", "V"), (target, "", "Return"),
        ])
        shortcut.reset_mock()
        pi.return_value = None
        dictation.paste_or_copy("Prompt.", target, pi_pid=456)
        shortcut.assert_called_once_with(target, "CTRL SHIFT", "V")

    @patch("dictation.pi_in_terminal", return_value=None)
    @patch("dictation.focused_kitty", return_value=("0xabc", 123))
    @patch("dictation.subprocess.Popen")
    def test_capture_on_press_and_cancel_on_close(self, popen, _focus, _pi):
        proc = popen.return_value
        proc.poll.return_value = None
        proc.wait.return_value = 1
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"XDG_RUNTIME_DIR": tmp}):
            task = dictation.Dictation(None)
            task.press()
            task.press()
            self.assertEqual(task.state, "recording")
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0][0], "pw-record")
            task.close()
            proc.send_signal.assert_called_once_with(dictation.signal.SIGINT)
            self.assertFalse(task.path.parent.exists())


if __name__ == "__main__":
    unittest.main()
