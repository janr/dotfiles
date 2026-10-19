"""Exercise the watcher's location selection without changing real displays."""
import json
from pathlib import Path
import subprocess
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "hypr/.config/hypr/scripts/awesome-workspaces"
FUNCTION = SCRIPT.read_text().split("apply_lid_monitor_state() {", 1)[1].split(
    "\nmonitor_signature()", 1
)[0]
FUNCTION = "apply_lid_monitor_state() {" + FUNCTION


class MonitorLayoutTest(unittest.TestCase):
    def apply(self, monitors, closed=False, api="lua"):
        shell = '''
            exec 3>&2
            laptop=eDP-1
            laptop_scale=1.5
            laptop_position=640x1440
            workspace_api="$1"
            state="$2"
            closed="$3"
            lid_closed() { [ "$closed" = yes ]; }
            external_monitor_count() { printf '%s' "$state" | jq '[.[] | select(.name != "eDP-1")] | length'; }
            hyprctl() {
                if [ "$1" = monitors ]; then printf '%s' "$state";
                else printf '%s\\n' "$*" >&3; fi
            }
        '''
        result = subprocess.run(
            ["sh", "-c", shell + FUNCTION + "\napply_lid_monitor_state", "test",
             api, json.dumps(monitors), "yes" if closed else "no"],
            capture_output=True, text=True, check=True,
        )
        return result.stderr

    def laptop(self, x=640, y=1440):
        return dict(name="eDP-1", description="BOE", x=x, y=y, scale=1.5)

    def dell(self):
        return dict(name="DP-7", description="Dell Inc. DELL S3425DW 9JHQF94")

    def test_sf_selected_by_identity(self):
        self.assertIn('position="220x720"', self.apply([self.laptop(), self.dell()]))

    def test_correct_sf_layout_is_noop(self):
        self.assertEqual("", self.apply([self.laptop(220, 720), self.dell()]))

    def test_disconnect_restores_home_position(self):
        self.assertIn('position="640x1440"', self.apply([self.laptop(220, 720)]))

    def test_home_unchanged(self):
        self.assertEqual("", self.apply([self.laptop()]))

    def test_closed_lid_disables_laptop(self):
        self.assertIn('disabled=true', self.apply([self.laptop(), self.dell()], closed=True))

    def test_closed_lid_without_external_keeps_laptop(self):
        self.assertIn('disabled=false', self.apply([self.laptop(220, 720)], closed=True))

    def test_already_disabled_is_noop(self):
        self.assertEqual("", self.apply([self.dell()], closed=True))

    def test_legacy_path_unchanged(self):
        self.assertIn("keyword monitor eDP-1,preferred,640x1440,1.5",
                      self.apply([self.laptop(), self.dell()], api="legacy"))


if __name__ == "__main__":
    unittest.main()
