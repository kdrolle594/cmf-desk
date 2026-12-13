from pathlib import Path

import make_shortcut


def test_desktop_entry_runs_the_venv_python():
    text = make_shortcut.desktop_entry(Path("/home/me/cmf desk/.venv/bin/python"), Path("/home/me/cmf desk"))
    assert 'Exec="/home/me/cmf desk/.venv/bin/python" "/home/me/cmf desk/run.py"' in text
    assert "Name=CMF Desk" in text and "Terminal=true" in text
    assert "Icon=/home/me/cmf desk/web/icon.svg" in text


def test_desktop_entry_escapes_special_characters():
    text = make_shortcut.desktop_entry(Path('/a/"x$y/python'), Path("/a"))
    assert 'Exec="/a/\\"x\\$y/python"' in text


def test_make_linux_writes_both_and_trusts_the_desktop_one(tmp_path):
    calls = []
    files = make_shortcut.make_linux(tmp_path / "Desktop", Path("/venv/bin/python"),
                                     apps=tmp_path / "apps", run=lambda cmd, **kw: calls.append(cmd))
    assert files == [tmp_path / "apps" / "cmf-desk.desktop", tmp_path / "Desktop" / "cmf-desk.desktop"]
    assert all(f.read_text().startswith("[Desktop Entry]") and f.stat().st_mode & 0o100 for f in files)
    assert calls == [["gio", "set", str(files[1]), "metadata::trusted", "true"]]


def test_make_linux_without_gio(tmp_path):
    def no_gio(cmd, **kw):
        raise FileNotFoundError("gio")
    files = make_shortcut.make_linux(tmp_path / "Desktop", Path("/p"), apps=tmp_path / "apps", run=no_gio)
    assert len(files) == 2


def test_make_windows_passes_paths_as_env(tmp_path):
    seen = {}

    def run(cmd, env, check):
        seen.update(cmd=cmd, env=env)
    venv = tmp_path / "Scripts"
    venv.mkdir()
    (venv / "pythonw.exe").write_text("")
    lnk = make_shortcut.make_windows(tmp_path, venv / "python.exe", tmp_path / "c.ico", run=run)
    assert lnk == tmp_path / "CMF Desk.lnk"
    env = seen["env"]
    assert env["CMF_LNK"] == str(lnk) and env["CMF_TARGET"] == str(venv / "pythonw.exe")
    assert env["CMF_ARGS"].endswith('run.py" --tray') and env["CMF_ICON"] == str(tmp_path / "c.ico")
    assert seen["cmd"][0] == "powershell" and "$env:CMF_LNK" in seen["cmd"][-1]


def test_make_icon(tmp_path):
    ico = make_shortcut.make_icon(tmp_path / "x" / "cmfdesk.ico")
    assert ico.read_bytes()[:4] == b"\x00\x00\x01\x00"   # ICO header
