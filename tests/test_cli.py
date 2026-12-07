"""``csf`` CLI channel: argument handling, formats and exit codes."""
import json
import os

import pytest

from commerce_scoring.channels.cli import main

pytest.importorskip("numpy")


def test_metrics(capsys):
    assert main(["metrics", "--format", "json"]) == 0
    assert {m["key"] for m in json.loads(capsys.readouterr().out)} >= {"rvi", "qai", "pcc", "evg"}


def test_score_files_and_documents(examples_dir, capsys, tmp_path):
    ex = lambda n: os.path.join(examples_dir, n)  # noqa: E731
    out = tmp_path / "report.json"
    rc = main(["score", "--profile", ex("profile.json"), "--csv", ex("catalog.csv"),
               "--markdown-dir", ex("enriched"), "--items", ex("items.json"),
               "--enrichments", ex("enrichments.json"), "--metrics", "pcc,qai",
               "--format", "table", "--out", str(out)])
    captured = capsys.readouterr()
    assert rc == 0
    assert "everyday-tote" in captured.out and "pcc" in captured.out
    report = json.loads(out.read_text())
    assert len(report["items"]) == 5 and set(report["summary"]) == {"pcc", "qai"}


def test_score_without_review_is_flat(examples_dir, capsys):
    ex = lambda n: os.path.join(examples_dir, n)  # noqa: E731
    assert main(["score", "--profile", ex("profile.json"), "--items", ex("items.json"),
                 "--enrichments", ex("enrichments.json"), "--review", "none",
                 "--metrics", "pcc", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["pcc"]["mean_delta"] == 0


def test_score_dimensions(examples_dir, capsys):
    assert main(["score-dimensions", "--input", os.path.join(examples_dir, "pairs.json"),
                 "--format", "summary", "--metrics", "pcc"]) == 0
    assert "pcc" in capsys.readouterr().out


def test_exit_codes(tmp_path, capsys):
    assert main(["score-dimensions", "--input", str(tmp_path / "missing.json")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text('{"pairs": []}')
    assert main(["score-dimensions", "--input", str(bad)]) == 2
    assert "error:" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        main(["no-such-command"])
    assert e.value.code == 2
