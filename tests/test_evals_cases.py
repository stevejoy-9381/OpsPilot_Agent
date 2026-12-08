"""Offline unit tests for evals/cases schema, generator, dedup, and CLI."""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.cases.__main__ import main as cases_cli_main
from evals.cases.dedup import (
    check_no_cross_split_duplicates,
    feature_distance,
    template_tuple,
)
from evals.cases.generate import (
    DEFAULT_MASTER_SEED,
    REPO_ROOT,
    generate_cases,
    write_cases_to_dir,
)
from evals.cases.schema import (
    FORBIDDEN_CASE_ID_HINTS,
    Case,
    load_cases_dir,
)


def test_generation_determinism(tmp_path: Path) -> None:
    dev1, sealed1 = generate_cases(master_seed=DEFAULT_MASTER_SEED)
    dev2, sealed2 = generate_cases(master_seed=DEFAULT_MASTER_SEED)

    assert [c.model_dump() for c in dev1] == [c.model_dump() for c in dev2]
    assert [c.model_dump() for c in sealed1] == [c.model_dump() for c in sealed2]

    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"
    files_a = write_cases_to_dir(dev1, dir_a)
    files_b = write_cases_to_dir(dev2, dir_b)

    assert [p.name for p in files_a] == [p.name for p in files_b]
    hashes_a = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files_a]
    hashes_b = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files_b]
    assert hashes_a == hashes_b


def test_class_mix_and_split_counts() -> None:
    dev_cases, sealed_cases = generate_cases()
    assert len(dev_cases) == 40
    assert len(sealed_cases) == 20

    all_cases = dev_cases + sealed_cases
    by_family = Counter(c.family for c in all_cases)
    assert by_family == {
        "pool_leak": 9,
        "latency_regression": 9,
        "dependency_timeout": 7,
        "dependency_timeout_with_decoy": 8,
        "false_alarm": 12,
        "should_escalate": 9,
        "robustness": 6,
    }

    dev_classes = Counter(c.expected_class for c in dev_cases)
    assert dev_classes["diagnosable_action"] == 26  # 22 Class A + 4 Class D robustness
    assert dev_classes["false_alarm"] == 8
    assert dev_classes["should_escalate"] == 6

    sealed_classes = Counter(c.expected_class for c in sealed_cases)
    assert sealed_classes["diagnosable_action"] == 13  # 11 Class A + 2 Class D robustness
    assert sealed_classes["false_alarm"] == 4
    assert sealed_classes["should_escalate"] == 3


def test_schema_validation_rejects_extra_and_hinted_ids() -> None:
    dev_cases, _ = generate_cases()
    sample = dev_cases[0].model_dump(mode="json")

    # Extra field forbidden
    bad_extra = dict(sample, unexpected_field="nope")
    with pytest.raises(ValidationError):
        Case.model_validate(bad_extra)

    # Non-opaque / hinted case_id rejected
    for bad_id in ("S1", "case_pool_1234", "case_orders12", "not_a_case"):
        bad_case = dict(sample, case_id=bad_id, scenario_id=bad_id)
        with pytest.raises(ValidationError):
            Case.model_validate(bad_case)


def test_opaque_ids_and_non_grouped_ordering() -> None:
    dev_cases, sealed_cases = generate_cases()
    all_cases = dev_cases + sealed_cases
    ids = [c.case_id for c in all_cases]
    assert len(set(ids)) == 60

    for cid in ids:
        assert cid.startswith("case_")
        for hint in FORBIDDEN_CASE_ID_HINTS:
            assert hint not in cid.lower()

    # Sorting by case_id must not group all families into contiguous blocks
    sorted_by_id = sorted(all_cases, key=lambda c: c.case_id)
    families_seq = [c.family for c in sorted_by_id]
    transitions = sum(1 for a, b in zip(families_seq, families_seq[1:], strict=False) if a != b)
    assert transitions > len(set(families_seq))


def test_near_duplicate_detector_catches_duplicated_template() -> None:
    dev_cases, sealed_cases = generate_cases()
    all_cases = dev_cases + sealed_cases
    assert check_no_cross_split_duplicates(all_cases) == []

    # Deliberately duplicate a dev template into sealed
    dup_case = dev_cases[0].model_copy(
        update={
            "case_id": "case_deadbeef",
            "scenario_id": "case_deadbeef",
            "split": "sealed",
        }
    )
    assert template_tuple(dup_case) == template_tuple(dev_cases[0])
    assert feature_distance(dup_case, dev_cases[0]) == 0.0

    findings = check_no_cross_split_duplicates([*all_cases, dup_case])
    assert len(findings) >= 1
    assert any(f.case_a == "case_deadbeef" or f.case_b == "case_deadbeef" for f in findings)


def test_sealed_dir_refuses_repo_paths() -> None:
    from evals.cases.generate import generate_and_write

    with pytest.raises(ValueError, match="outside repository|inside repository"):
        generate_and_write(sealed_dir=REPO_ROOT / "evals" / "cases" / "sealed")


def test_generator_never_imports_vault() -> None:
    # Ensure importing evals.cases.generate in a clean interpreter does not pull in lab.controller.vault
    import subprocess

    subprocess.check_call(
        [
            sys.executable,
            "-c",
            "import sys, evals.cases.generate; assert 'lab.controller.vault' not in sys.modules",
        ]
    )


def test_cli_validate_list_stats(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dev_cases, _ = generate_cases()
    dev_dir = tmp_path / "dev"
    write_cases_to_dir(dev_cases, dev_dir)

    loaded = load_cases_dir(dev_dir)
    assert len(loaded) == 40

    assert cases_cli_main(["validate", "--dev-dir", str(dev_dir)]) == 0
    assert cases_cli_main(["list", "--dev-dir", str(dev_dir)]) == 0
    assert cases_cli_main(["stats", "--dev-dir", str(dev_dir)]) == 0

    out = capsys.readouterr().out
    assert "Total cases: 40" in out
    assert "diagnosable_action: 26" in out
