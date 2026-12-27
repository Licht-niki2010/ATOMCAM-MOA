"""CI 設定（ワークフローのパス・内容）の健全性テスト。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_workflow_dir_has_no_space():
    assert (ROOT / ".github" / "workflows" / "build.yml").is_file()
    assert not (ROOT / ".github" / " workflows").exists()


def test_workflow_runs_compile_and_pytest():
    text = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert "compileall -q src" in text
    assert "pytest" in text
    assert "requirements-dev.txt" in text
