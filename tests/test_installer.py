"""Logika instalatora Windows: bezpieczne foldery, aktualizacja, wycofanie po błędzie, deinstalacja."""

from __future__ import annotations

import importlib.util
import os
import sys
import zipfile
from pathlib import Path

import pytest

SETUP = Path(__file__).resolve().parents[1] / "packaging" / "installer" / "setup.py"


@pytest.fixture
def st(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("rf_setup", SETUP)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    payload = tmp_path / "payload.zip"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ReelForge.exe", b"MZ" + os.urandom(3000))
        z.writestr("_internal/lib/a.dll", os.urandom(50_000))
        z.writestr("Odinstaluj ReelForge.exe", b"MZ")
    monkeypatch.setattr(mod, "payload_path", lambda: payload)
    monkeypatch.setattr(mod, "app_running", lambda: False)
    monkeypatch.setattr(mod, "unregister", lambda: None)
    monkeypatch.setattr(mod, "registered_dir", lambda: None)
    mod.PAYLOAD = payload
    return mod


def test_install_update_and_uninstall(st, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    target = tmp_path / "Apps" / "ReelForge"
    steps: list[float] = []
    assert st.install(target, False, False, False, lambda p, _m: steps.append(p)) == []
    assert (target / "ReelForge.exe").exists() and (target / st.MARKER).exists() and steps[-1] == 100
    (target / "stary.txt").write_text("x")
    st.install(target, False, False, False)
    assert not (target / "stary.txt").exists()
    assert [p.name for p in (tmp_path / "Apps").iterdir()] == ["ReelForge"]  # bez folderów tymczasowych
    st.uninstall(target, keep_data=True)
    assert not target.exists()


def test_never_takes_over_foreign_folder(st, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    mine = tmp_path / "Moje"
    mine.mkdir()
    (mine / "wazne.docx").write_text("dane")
    assert st.resolve_target(mine) == mine / "ReelForge"
    st.install(mine, False, False, False)
    assert (mine / "wazne.docx").read_text() == "dane" and (mine / "ReelForge" / "ReelForge.exe").exists()
    with pytest.raises(st.SetupError):
        st.uninstall(mine, keep_data=True)
    assert (mine / "wazne.docx").exists()


def test_protected_and_invalid_paths(st, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    for p in (Path(Path.home().anchor), Path.home()):
        assert st.resolve_target(p) == p / "ReelForge"
    with pytest.raises(st.SetupError):
        st.resolve_target(Path("wzgledna"))
    f = tmp_path / "plik.txt"
    f.write_text("x")
    with pytest.raises(st.SetupError):
        st.resolve_target(f)
    busy = tmp_path / "Zajety"
    (busy / "ReelForge").mkdir(parents=True)
    (busy / "x.txt").write_text("x")
    (busy / "ReelForge" / "obcy.txt").write_text("x")
    with pytest.raises(st.SetupError):
        st.resolve_target(busy)


def test_corrupted_payload_keeps_previous_version(st, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    target = tmp_path / "Apps" / "ReelForge"
    st.install(target, False, False, False)
    before = (target / "ReelForge.exe").read_bytes()
    data = bytearray(st.PAYLOAD.read_bytes())
    with zipfile.ZipFile(st.PAYLOAD) as z:
        off = z.getinfo("_internal/lib/a.dll").header_offset
    data[off + 200: off + 260] = b"\0" * 60
    bad = tmp_path / "bad.zip"
    bad.write_bytes(bytes(data))
    monkeypatch.setattr(st, "payload_path", lambda: bad)
    with pytest.raises(st.SetupError):
        st.install(target, False, False, False)
    assert (target / "ReelForge.exe").read_bytes() == before
    assert [p.name for p in (tmp_path / "Apps").iterdir()] == ["ReelForge"]


def test_missing_payload_and_disk_space(st, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(st, "payload_path", lambda: None)
    with pytest.raises(st.SetupError, match="niekompletny"):
        st.install(tmp_path / "X", False, False, False)
    monkeypatch.setattr(st, "payload_path", lambda: st.PAYLOAD)
    monkeypatch.setattr(st.shutil, "disk_usage", lambda _p: type("U", (), {"free": 1024})())
    with pytest.raises(st.SetupError, match="miejsca"):
        st.install(tmp_path / "Y", False, False, False)
    assert not (tmp_path / "Y").exists()


def test_payload_appended_to_executable_is_readable(tmp_path: Path) -> None:
    """Instalator = program + doklejony ZIP: zipfile musi czytać archiwum mimo danych na początku pliku."""
    zpath = tmp_path / "p.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ReelForge.exe", b"MZ" * 100)
    exe = tmp_path / "setup.exe"
    exe.write_bytes(b"MZ" + os.urandom(200_000) + zpath.read_bytes())
    with zipfile.ZipFile(exe) as z:
        assert z.testzip() is None and z.read("ReelForge.exe") == b"MZ" * 100


@pytest.mark.skipif(sys.platform != "win32", reason="skróty Windows")
def test_shortcut_creation(st, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    lnk = tmp_path / "ReelForge.lnk"
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "notepad.exe"
    st.make_shortcut(lnk, exe, exe)
    assert lnk.exists() and lnk.stat().st_size > 0
