"""Tests that freeze_snapshots.py sealed mode never leaks labels, oracle, family, class, or scripted results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from evals.cases.schema import Case
from scripts import freeze_snapshots

FORBIDDEN_SEALED_STDOUT_TOKENS = (
    "oracle",
    "scripted",
    "family",
    "expected_class",
    "diagnosable_action",
    "false_alarm",
    "should_escalate",
    "pool_leak",
    "latency_regression",
    "dependency_timeout",
    "ground_truth",
    "suspect",
    "unhealthy",
    "healthy",
    "diagnosed",
)


def _copy_sample_case_as_sealed(dev_dir: Path, dst_dir: Path) -> str:
    sample = sorted(dev_dir.glob("*.yaml"))[0]
    case = Case.model_validate(
        __import__("yaml").safe_load(sample.read_text(encoding="utf-8"))
    )
    sealed_case = case.model_copy(update={"split": "sealed"})
    dst_dir.mkdir(parents=True, exist_ok=True)
    (dst_dir / f"{sealed_case.case_id}.yaml").write_text(
        __import__("yaml").safe_dump(sealed_case.model_dump(mode="json")),
        encoding="utf-8",
    )
    return sealed_case.case_id


def test_sealed_mode_stdout_and_progress_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dev_dir = Path(__file__).resolve().parents[1] / "evals" / "cases" / "dev"
    sealed_cases_dir = tmp_path / "sealed_cases"
    sealed_snaps_dir = tmp_path / "sealed_snaps"
    sealed_prog = tmp_path / "progress_sealed.json"
    case_id = _copy_sample_case_as_sealed(dev_dir, sealed_cases_dir)

    async def _fake_freeze_single_case(**kwargs: Any) -> dict[str, Any]:
        snap_dir: Path = kwargs["snapshot_dir"]
        snap_dir.mkdir(parents=True, exist_ok=True)
        (snap_dir / "snapshot_meta.json").write_text(
            json.dumps({"time_scale": kwargs["time_scale"]}), encoding="utf-8"
        )
        return {
            "status": "frozen",
            "snapshot_hash": "deadbeef" * 8,
            "seconds": 12.34,
            "time_scale": kwargs["time_scale"],
            "oracle_verdict": "unhealthy",
            "leakage_scan": "PASS",
            "scripted_result": "diagnosed",
            "suspect": False,
            "suspect_reasons": [],
        }

    monkeypatch.setattr(freeze_snapshots, "freeze_single_case", _fake_freeze_single_case)
    monkeypatch.setattr(freeze_snapshots, "_update_manifest_snapshot_hashes", lambda *a, **kw: None)

    rc = freeze_snapshots.main(
        [
            "--split",
            "sealed",
            "--cases",
            case_id,
            "--sealed-cases-dir",
            str(sealed_cases_dir),
            "--snapshots-dir",
            str(sealed_snaps_dir),
            "--progress-file",
            str(sealed_prog),
            "--time-scale",
            "0.4",
        ]
    )
    assert rc == 0

    captured = capsys.readouterr()
    combined = (captured.out + "\n" + captured.err).lower()
    assert case_id in combined
    assert "valid" in combined
    assert "12.34s" in combined
    assert ("deadbeef" * 8) in combined

    for forbidden in FORBIDDEN_SEALED_STDOUT_TOKENS:
        assert forbidden not in combined, f"Sealed mode output leaked forbidden token: {forbidden!r}"

    # Progress file must exist outside repo and contain full details
    assert sealed_prog.is_file()
    prog_data = json.loads(sealed_prog.read_text(encoding="utf-8"))
    assert prog_data["cases"][case_id]["oracle_verdict"] == "unhealthy"


def test_sealed_mode_refuses_repo_progress_file(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    bad_prog = repo_root / "data" / "should_not_exist_sealed.json"
    with pytest.raises(ValueError, match="outside repo"):
        freeze_snapshots.main(
            [
                "--split",
                "sealed",
                "--sealed-cases-dir",
                str(repo_root / "evals" / "cases" / "dev"),
                "--progress-file",
                str(bad_prog),
            ]
        )


def test_skip_prints_stored_oracle_from_snapshot_meta_and_hash_includes_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from evals.runner import compute_snapshot_sha256

    dev_dir = Path(__file__).resolve().parents[1] / "evals" / "cases" / "dev"
    sample = sorted(dev_dir.glob("*.yaml"))[0]
    case_id = sample.stem
    snaps_dir = tmp_path / "snaps"
    snap_dir = snaps_dir / case_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    meta_file = snap_dir / "snapshot_meta.json"
    meta_file.write_text(
        json.dumps({"case_id": case_id, "time_scale": 0.4, "oracle_verdict": "unhealthy"}),
        encoding="utf-8",
    )
    snap_hash = compute_snapshot_sha256(snap_dir)

    # Progress file has a stale/different oracle_verdict, but SKIP must print snapshot_meta.json's stored verdict.
    prog_file = tmp_path / "progress_dev.json"
    prog_file.write_text(
        json.dumps(
            {
                "split": "dev",
                "total_wall_seconds": 10.0,
                "cases": {
                    case_id: {
                        "status": "frozen",
                        "snapshot_hash": snap_hash,
                        "time_scale": 0.4,
                        "oracle_verdict": "healthy",
                        "leakage_scan": "PASS",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(freeze_snapshots, "_update_manifest_snapshot_hashes", lambda *a, **kw: None)
    rc = freeze_snapshots.main(
        [
            "--split",
            "dev",
            "--cases",
            case_id,
            "--snapshots-dir",
            str(snaps_dir),
            "--progress-file",
            str(prog_file),
            "--time-scale",
            "0.4",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "SKIP" in out
    assert "oracle=unhealthy" in out

    # Changing oracle_verdict in snapshot_meta.json must change snapshot_sha256
    meta_file.write_text(
        json.dumps({"case_id": case_id, "time_scale": 0.4, "oracle_verdict": "healthy"}),
        encoding="utf-8",
    )
    assert compute_snapshot_sha256(snap_dir) != snap_hash

