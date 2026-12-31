"""Exercise the portable files without requiring PyInstaller or a Windows host."""
from pathlib import Path
import zipfile

import pytest

from core import __version__
from scripts import build_windows_ui as windows


def test_portable_guide_and_skill_are_self_contained(tmp_path):
    root = Path(__file__).resolve().parents[1]
    bundle = tmp_path / "AntiGamblingTrader"
    bundle.mkdir()
    windows._write_starter(root, bundle, tmp_path)
    guide = (bundle / "新手教學.html").read_text(encoding="utf-8")
    assert all(s in guide for s in (
        'id="ai"', 'href="#ai"', "AI-Research", "42 筆", "600 TWD",
        "$ai-strategy-discovery", "<table>", "quickstart.html",
    ))
    assert "<script" not in guide and '.md"' not in guide
    for asset in ("AntiGamblingTrader-windows-x64.zip", "ai-strategy-discovery.zip"):
        assert f"/releases/latest/download/{asset}" in guide
    assert f"v{__version__}" in guide and "跨標的" in guide
    with zipfile.ZipFile(tmp_path / "ai-strategy-discovery.zip") as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)) == len(windows._SKILL_FILES) + 3
        for script in ("rotation.py", "rotation_study.py", "paper_review.py", "review_strategies.py"):
            assert "AI-Research/" + windows._SKILL_PATH.as_posix() + "/scripts/" + script in names
        policy = (root / "SECURITY.md").read_bytes()
        assert (bundle / "SECURITY.md").read_bytes() == policy
        assert archive.read("AI-Research/SECURITY.md") == policy
        assert "SECURITY.md" in windows._DELIVERY_README
        assert "/security/advisories/new" in guide
        assert archive.read("AI-Research/新手教學.html").decode() == guide
        for relative in (Path("LICENSE"), *(
            windows._SKILL_PATH / name for name in windows._SKILL_FILES
        )):
            packaged = "AI-Research/" + relative.as_posix()
            assert archive.read(packaged) == (root / relative).read_bytes()
            assert (bundle / packaged).read_bytes() == archive.read(packaged)


def test_starter_refuses_an_incomplete_skill(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/beginner.md").write_text("---\ntitle: Guide\n---\n# Demo")
    (tmp_path / "LICENSE").write_text("test")
    bundle = tmp_path / "app"
    bundle.mkdir()
    with pytest.raises(RuntimeError, match="SKILL.md"):
        windows._write_starter(tmp_path, bundle, tmp_path)
    assert not (tmp_path / "ai-strategy-discovery.zip").exists()


def test_starter_requires_the_security_policy(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    bundle = tmp_path / "app"
    bundle.mkdir()
    original = windows._project_file

    def without_policy(folder, path):
        return original(tmp_path if path.name == "SECURITY.md" else folder, path)

    monkeypatch.setattr(windows, "_project_file", without_policy)
    with pytest.raises(RuntimeError, match="SECURITY.md"):
        windows._write_starter(root, bundle, tmp_path)
    assert not (tmp_path / "ai-strategy-discovery.zip").exists()
