"""Render README screenshots of the dashboard with headless Chrome (light and dark)."""
from __future__ import annotations

import functools
import http.server
import shutil
import subprocess
import threading
from pathlib import Path

from . import config as C

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
]
SHOTS = {
    "dashboard_light.png": ("#geo=Alberta&period=12m", "light", (1440, 1560)),
    "dashboard_dark.png": ("#geo=F02&period=24m&spc=F02:pia_p90", "dark", (1440, 1560)),
    "dashboard_full.png": ("#geo=Alberta&period=12m", "light", (1440, 3300)),
}


def _chrome() -> str:
    for c in CHROME_CANDIDATES:
        if Path(c).exists() or shutil.which(c):
            return c
    raise SystemExit("Chrome/Chromium not found")


def render(out: Path = C.FIGURES) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(C.SITE))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    chrome, done = _chrome(), {}
    try:
        for name, (hash_, theme, (w, h)) in SHOTS.items():
            flags = ["--force-dark-mode", "--blink-settings=preferredColorScheme=0"] if theme == "dark" else \
                    ["--blink-settings=preferredColorScheme=1"]
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", *flags,
                            f"--window-size={w},{h}", "--virtual-time-budget=10000",
                            f"--screenshot={out / name}", f"http://127.0.0.1:{port}/{hash_}"],
                           check=True, capture_output=True, timeout=120)
            done[name] = (out / name).stat().st_size
    finally:
        srv.shutdown()
    return done
