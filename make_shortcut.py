"""Put a CMF Desk shortcut on the desktop. Run it once, with the venv's Python:

    Windows:  .venv\\Scripts\\python.exe make_shortcut.py
    Ubuntu:   .venv/bin/python make_shortcut.py

Windows: "CMF Desk.lnk" starts it in the tray with no console window (like Start with Windows) and
opens the app in the browser. Starting it again while it runs just opens the page.
Linux: "cmf-desk.desktop" on the desktop and in the app menu; it runs in a terminal window you close to quit.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
NAME = "CMF Desk"

# Paths go in through environment variables, so no quoting can break the script.
PS_SCRIPT = r"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CMF_LNK)
$s.TargetPath = $env:CMF_TARGET
$s.Arguments = $env:CMF_ARGS
$s.WorkingDirectory = $env:CMF_DIR
$s.IconLocation = $env:CMF_ICON
$s.Description = "Start CMF Desk"
$s.Save()
"""


def windows_desktop(run=subprocess.run) -> Path:
    """The real Desktop folder (OneDrive can move it)."""
    out = run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
              capture_output=True, text=True, check=True).stdout.strip()
    return Path(out) if out else Path.home() / "Desktop"


def make_icon(dest: Path) -> Path:
    """Save the tray icon as an .ico for the shortcut."""
    from backend.tray import _image
    dest.parent.mkdir(parents=True, exist_ok=True)
    _image().save(dest, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    return dest


def make_windows(desktop: Path, python: Path, icon: Path, run=subprocess.run) -> Path:
    pythonw = python.with_name("pythonw.exe")
    lnk = desktop / f"{NAME}.lnk"
    env = {**os.environ, "CMF_LNK": str(lnk), "CMF_TARGET": str(pythonw if pythonw.exists() else python),
           "CMF_ARGS": f'"{REPO / "run.py"}" --tray', "CMF_DIR": str(REPO), "CMF_ICON": str(icon)}
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PS_SCRIPT],
        env=env, check=True)
    return lnk


def _quote(p: Path) -> str:
    """Quote a path for a .desktop Exec line."""
    s = str(p)
    for ch in ("\\", '"', "`", "$"):
        s = s.replace(ch, "\\" + ch)
    return f'"{s}"'


def desktop_entry(python: Path, repo: Path = REPO) -> str:
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={NAME}",
        "Comment=Companion app for the CMF watch",
        f"Exec={_quote(python)} {_quote(repo / 'run.py')}",
        f"Path={repo}",
        f"Icon={repo / 'web' / 'icon.svg'}",
        "Terminal=true",
        "Categories=Utility;",
        "",
    ])


def linux_desktop(run=subprocess.run) -> Path:
    try:
        out = run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip()
    except OSError:
        out = ""
    return Path(out) if out else Path.home() / "Desktop"


def make_linux(desktop: Path, python: Path, apps: Path | None = None, run=subprocess.run) -> list[Path]:
    text = desktop_entry(python)
    apps = apps or Path.home() / ".local" / "share" / "applications"
    written = []
    for folder in (apps, desktop):
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / "cmf-desk.desktop"
        f.write_text(text)
        f.chmod(0o755)
        written.append(f)
    try:   # GNOME only launches desktop icons marked trusted; harmless where gio is missing
        run(["gio", "set", str(written[-1]), "metadata::trusted", "true"], capture_output=True)
    except OSError:
        pass
    return written


def main() -> int:
    python = Path(sys.executable)
    if sys.platform == "win32":
        from backend import config
        icon = make_icon(config.DIR / "cmfdesk.ico")
        lnk = make_windows(windows_desktop(), python, icon)
        print(f"Made {lnk}. Double-click it to start CMF Desk.")
    else:
        files = make_linux(linux_desktop(), python)
        print("Made " + " and ".join(map(str, files)) + ".")
        print("If the desktop icon says it isn't trusted, right-click it and pick Allow Launching.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
