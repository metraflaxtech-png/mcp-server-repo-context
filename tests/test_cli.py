import json
from pathlib import Path

from repo_context.cli import main


def test_pack_format_json_outputs_structured_payload(tmp_path: Path, capsys) -> None:
    (tmp_path / "README.md").write_text("# Demo\n\nHello world.\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")

    code = main(["pack", "--root", str(tmp_path), "--budget", "4000", "--format", "json"])
    captured = capsys.readouterr()

    assert code == 0
    payload = json.loads(captured.out)
    assert set(payload.keys()) == {"tokens", "included", "skipped", "text"}
    assert isinstance(payload["tokens"], int) and payload["tokens"] > 0
    assert "README.md" in payload["included"]
    assert isinstance(payload["skipped"], list)
    assert "# Repository:" in payload["text"]


def test_pack_default_format_is_markdown(tmp_path: Path, capsys) -> None:
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")

    code = main(["pack", "--root", str(tmp_path), "--budget", "4000"])
    captured = capsys.readouterr()

    assert code == 0
    assert "# Repository:" in captured.out
    assert "files included" in captured.err


def test_pack_pin_cli_puts_pinned_file_first(tmp_path: Path, capsys) -> None:
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")

    code = main(["pack", "--root", str(tmp_path), "--budget", "4000", "--pin", "app.py"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.out.index("## File: app.py") < captured.out.index("## File: README.md")
