import http.client
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deck
import dictation
from pi_activity import PiActivity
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
        for api, args in (("legacy", ["movetoworkspace", "12"]),
                          ("lua", ['hl.dsp.window.move({ workspace = "12" })'])):
            with self.subTest(api=api), patch.dict("os.environ", {"HYPR_WORKSPACE_API": api}):
                self.assertTrue(deck.move_window(nav.offset + 3))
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

    def test_builtin_action_icons_work_without_downloads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(deck, "ASSETS", Path(tmp)), \
             patch.object(deck, "BUNDLED_ASSETS", Path(tmp)), \
             patch("deck.native_key", side_effect=lambda _, image: image):
            deck.action_mask.cache_clear()
            deck.pi_logo.cache_clear()
            try:
                for symbol in (*deck.ACTION_ASSETS, "pi-MODEL", "pi-THINK"):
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
