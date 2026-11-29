import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent


def install_dependencies() -> None:
    requirements = ROOT / "requirements.txt"
    marker = Path(sys.prefix) / ".uy-sheberi-requirements"
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    if not marker.is_file() or marker.read_text(encoding="ascii") != digest:
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(requirements)], check=True)
        marker.write_text(digest, encoding="ascii")


def is_running(url: str, demo: bool) -> bool:
    try:
        with urlopen(url + "health", timeout=0.5) as response:
            return json.load(response) == {"app": "uy-sheberi", "demo": demo}
    except (URLError, OSError, ValueError):
        return False


def open_when_ready(url: str, demo: bool) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if is_running(url, demo):
            webbrowser.open(url)
            return
        time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the local Uy Sheberi site.")
    parser.add_argument("mode", choices=("demo", "normal"), default="demo", nargs="?")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    demo = args.mode == "demo"
    port = 8028 if demo else 8029
    url = f"http://127.0.0.1:{port}/"
    if is_running(url, demo):
        print(url)
        if not args.no_browser:
            webbrowser.open(url)
        return
    if args.install:
        install_dependencies()
    os.environ["UY_SHEBERI_DEMO"] = "1" if demo else "0"
    os.environ.setdefault("UY_SHEBERI_DATA", str(ROOT / "data" / "demo" if demo else ROOT / "data"))
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url, demo), daemon=True).start()

    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
