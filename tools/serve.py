"""Build the firmware, serve web/ on http://localhost:8000 and open the browser.

Usage:  python -m tools.serve [--port 8000] [--no-browser]
(Browsers do not load JavaScript modules from file://, hence the small server.)
"""

import argparse
import functools
import http.server
import os
import threading
import webbrowser

from tools import build

WEB = os.path.join(build.ROOT, "web")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    build.build_all()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    url = f"http://localhost:{args.port}/"
    print(f"Serving {WEB} at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
