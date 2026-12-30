"""Offline regression checks for a single screenshot's text and CLI input."""

import io
import json
from pathlib import Path

import pytest

from core.cli import main
from core.ingest import screenshot


def test_ocr_budget_is_inclusive_for_unicode_and_checked_before_parsing(monkeypatch):
    limit = 65_536
    valid = "方向：做多".ljust(limit, "　")
    assert screenshot.parse_ocr_text(valid).value("side") == "long"

    def unexpected_normalization(_):
        pytest.fail("over-limit inputs must stop before parsing")

    monkeypatch.setattr(screenshot, "_meaningful_lines", unexpected_normalization)
    with pytest.raises(ValueError, match="65,536"):
        screenshot.parse_ocr_text(valid + "字")


def test_image_engine_output_has_the_same_limit(tmp_path):
    image = tmp_path / "sample.png"
    image.touch()
    with pytest.raises(ValueError, match="65,536"):
        screenshot.parse_screenshot_image(image, ocr_engine=lambda _: "A" * 65_537)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp950"])
def test_cli_accepts_supported_encodings_at_limit(tmp_path, encoding):
    path = tmp_path / "文字 輸入.txt"
    path.write_text("方向：做空".rjust(65_536), encoding=encoding)
    output = tmp_path / "review.json"
    assert main(["scan-screenshot", "--text-file", str(path), "--json", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["safe_fields"]["side"]["value"] == "short"


@pytest.mark.parametrize("source", ["inline", "utf-8-sig", "cp950", "decode-error"])
def test_cli_rejects_invalid_input_without_partial_report(tmp_path, capsys, source):
    output = tmp_path / "review.json"
    text = "方向：做多".ljust(65_537, "字")
    if source == "inline":
        args = ["--text", text]
    else:
        path = tmp_path / "input.txt"
        raw = b"\xff" if source == "decode-error" else text.encode(source)
        path.write_bytes(raw)
        args = ["--text-file", str(path)]
    assert main(["scan-screenshot", *args, "--json", str(output)]) == 1
    captured = capsys.readouterr()
    assert ("編碼" if source == "decode-error" else "65,536") in captured.err
    assert not output.exists() and not captured.out
    assert "做多" not in captured.err and "Traceback" not in captured.err
    if source != "inline":
        assert path.read_bytes() == raw


def test_cli_limits_read_before_loading_the_whole_file(monkeypatch, tmp_path):
    path = tmp_path / "ocr.txt"
    path.touch()
    original = Path.open
    reads = []

    class RecordingReader(io.StringIO):
        def read(self, size=-1):
            reads.append(size)
            return super().read(size)

    def open_fixture(self, *args, **kwargs):
        if self == path:
            return RecordingReader("方向：做多")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_fixture)
    assert main(["scan-screenshot", "--text-file", str(path)]) == 0
    assert reads == [65_537]


@pytest.mark.parametrize("rows", [8, 80, 800])
def test_statement_processing_work_scales_with_input(monkeypatch, rows):
    """Count text passed to field extraction, independent of CI machine speed."""
    real = screenshot._direction_fragments
    calls = chars = fields = 0

    def observe(lines, index):
        nonlocal calls, chars, fields
        calls += 1
        for kind, value, evidence in real(lines, index):
            chars += len(value)
            fields += 1
            yield kind, value, evidence

    monkeypatch.setattr(screenshot, "_direction_fragments", observe)
    text = "\n".join(f"Side: Long | Action: Buy | Shares: {i+1}" for i in range(rows))
    result = screenshot.parse_ocr_text(text)
    assert result.value("side") == "long" and result.value("action") == "buy"
    assert calls == rows and fields == 2 * rows
    assert chars == rows * (len("Long") + len("Buy"))
