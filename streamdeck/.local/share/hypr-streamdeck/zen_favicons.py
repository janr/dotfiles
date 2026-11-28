"""Local browser favicon bridge. No browsing data is written or sent off-host."""

import base64
import hmac
import io
import json
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote_to_bytes, urlsplit

from PIL import Image

from workspace_apps import APP_CLASSES

PORT = 48173
LIMIT = 560_000
MAX_IMAGE = 200_000
BROWSERS = {
    "zen": (re.compile(r"\s+[—–-]\s+Zen(?: Browser)?$", re.I), 15),
    "chrome": (re.compile(r"\s+[—–-]\s+Google Chrome$", re.I), 75),
}


def cache_path():
    home = Path.home()
    paths = [p for root in (home / ".var/app/app.zen_browser.zen/.zen", home / ".zen")
             for p in root.glob("*/favicons.sqlite")]
    return max(paths, key=lambda p: p.stat().st_mtime, default=None)


def cached_icon(url, page=""):
    if url.startswith("data:image/"):
        head, sep, payload = url.partition(",")
        if not sep:
            return None
        return (base64.b64decode(payload, validate=True) if head.endswith(";base64")
                else unquote_to_bytes(payload))
    if not url.startswith(("https://", "http://")) and not page:
        return None
    path = cache_path()
    if path is None:
        return None
    for params in ("?mode=ro", "?mode=ro&immutable=1"):
        try:
            with closing(sqlite3.connect(path.as_uri() + params, uri=True, timeout=0.05)) as conn:
                # immutable is a fallback for sandboxed profiles that don't expose a WAL index.
                row = conn.execute("""SELECT data FROM moz_icons WHERE icon_url = ?
                    AND length(data) BETWEEN 1 AND ? ORDER BY width DESC LIMIT 1""",
                                   (url, MAX_IMAGE)).fetchone()
                if row:
                    return row[0]
                if page:
                    # The current tab may report a generated icon that hasn't
                    # been persisted. Reuse an icon Zen cached for this origin.
                    prefix = page + "/"
                    row = conn.execute("""SELECT i.data FROM moz_pages_w_icons p
                        JOIN moz_icons_to_pages m ON m.page_id = p.id
                        JOIN moz_icons i ON i.id = m.icon_id
                        WHERE substr(p.page_url, 1, ?) = ?
                          AND length(i.data) BETWEEN 1 AND ?
                        ORDER BY (p.page_url = ?) DESC, i.expire_ms DESC, i.width DESC LIMIT 1""",
                                       (len(prefix), prefix, MAX_IMAGE, prefix)).fetchone()
                    if row:
                        return row[0]
        except sqlite3.Error:
            continue
    return None


@lru_cache(maxsize=64)
def render_icon(url, retry_generation, page=""):
    """Return a small RGBA icon; negative cache entries expire on the next generation."""
    try:
        try:
            data = cached_icon(url, page)
        except ValueError:
            data = None
        if not data and page and url.startswith("data:"):
            data = cached_icon("", page)
        if not data or len(data) > MAX_IMAGE:
            return None
        if re.match(rb"\s*(?:<\?xml[^>]*>\s*)?<svg\b", data):
            from cairosvg.surface import PNGSurface

            # Even references inside a cached SVG may not read files or make requests.
            data = PNGSurface.convert(bytestring=data, output_width=36, output_height=36,
                                      url_fetcher=lambda *_: b"")
        with Image.open(io.BytesIO(data)) as image:
            if max(image.size) > 512:
                return None
            icon = image.convert("RGBA")
            icon.thumbnail((36, 36), Image.Resampling.LANCZOS)
            return icon
    except Exception:
        return None


def match_windows(clients, tabs, workspace_ids, browser="zen"):
    windows = [w for w in clients if w.get("mapped", True) and
               APP_CLASSES.get(w.get("class", "").casefold(),
                               APP_CLASSES.get(w.get("initialClass", "").casefold())) == browser]
    suffix, _ = BROWSERS[browser]
    titles = [suffix.sub("", w.get("title", "")).strip() for w in windows]
    client_counts = Counter(titles)
    tab_counts = Counter(title for title, _ in tabs)
    icons = {title: icon for title, icon in tabs if tab_counts[title] == 1 and icon}
    # Multiple windows of this browser on one workspace stay generic.
    workspaces = Counter(w.get("workspace", {}).get("id") for w in windows)
    result = {}
    for window, title in zip(windows, titles):
        workspace = window.get("workspace", {}).get("id")
        if workspace in workspace_ids and workspaces[workspace] == 1 and client_counts[title] == 1 and title in icons:
            result[workspace] = icons[title]
    return result


class BrowserFavicons:
    def __init__(self):
        self.snapshots = {}
        self.server = None

    def start(self):
        config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "hypr-streamdeck"
        tokens = {}
        for browser in BROWSERS:
            try:
                token = (config / f"{browser}-token").read_text().strip()
            except OSError:
                continue
            if re.fullmatch(r"[0-9a-f]{64}", token):
                tokens[f"/{browser}-favicons"] = (browser, f"Bearer {token}".encode())
        if not tokens:
            return
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(1)
                super().setup()

            def log_message(self, *_):
                pass

            def do_POST(self):
                endpoint = tokens.get(self.path)
                if endpoint is None or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                    self.send_error(404)
                    return
                browser, expected_auth = endpoint
                auth = self.headers.get("Authorization", "").encode("latin-1")
                if not hmac.compare_digest(auth, expected_auth):
                    self.send_error(403)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= LIMIT:
                        raise ValueError
                    value = json.loads(self.rfile.read(size))
                    if not isinstance(value, list) or len(value) > 32:
                        raise ValueError
                    tabs = []
                    for item in value:
                        title, icon = item["title"], item["icon"]
                        if not isinstance(title, str) or not isinstance(icon, str) or len(title) > 1024 or len(icon) > 16000:
                            raise ValueError
                        page = item.get("page", "")
                        if browser == "chrome" and (page or (icon and not icon.startswith("data:image/png;base64,"))):
                            raise ValueError
                        if not isinstance(page, str) or len(page) > 512:
                            raise ValueError
                        if page:
                            parts = urlsplit(page)
                            if parts.scheme not in ("http", "https") or not parts.hostname or page != f"{parts.scheme}://{parts.netloc}" or parts.username is not None:
                                raise ValueError
                        tabs.append((title.strip(), (icon, page) if page else icon))
                    now = time.monotonic()
                    _, max_age = BROWSERS[browser]
                    previous = bridge.snapshots.get(browser)
                    if previous is None or now - previous[0] > max_age:
                        print(f"{browser.title()} favicon add-on connected", flush=True)
                    bridge.snapshots[browser] = (now, tuple(tabs))
                except (OSError, ValueError, TypeError, KeyError):
                    self.send_error(400)
                    return
                self.send_response(204)
                self.end_headers()

        try:
            self.server = HTTPServer(("127.0.0.1", PORT), Handler)
        except OSError as exc:
            print(f"Browser favicon bridge unavailable: {exc}", flush=True)
            return
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        print("Browser favicon bridge ready", flush=True)

    def match(self, clients, badges):
        now = time.monotonic()
        generation = int(now // 15)
        icons = {}
        for browser, (_, max_age) in BROWSERS.items():
            updated, tabs = self.snapshots.get(browser, (0, ()))
            if now - updated > max_age or not tabs:
                continue
            workspace_ids = {ws for ws, app in badges.items() if app == browser}
            for workspace, ref in match_windows(clients, tabs, workspace_ids, browser).items():
                icons[workspace] = (ref[0], generation, ref[1]) if isinstance(ref, tuple) else (ref, generation)
        return icons

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
