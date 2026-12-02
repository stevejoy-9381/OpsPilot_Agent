"""Tests for final evaluation report generation and claims verification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.generate_eval_report import write_outputs
import scripts.verify_eval_claims as vc


def test_generate_report_and_verify_claims_pass() -> None:
    data = write_outputs()
    assert data["setup"]["total_cases"] == 60
    assert data["setup"]["dev_count"] == 40
    assert data["setup"]["sealed_count"] == 20
    assert vc.verify_claims() == []


def test_verify_claims_fails_when_resume_number_is_tampered(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report_copy = tmp_path / "EVAL_REPORT.md"
    orig_text = vc.REPORT_MD_PATH.read_text(encoding="utf-8")
    tampered = orig_text.replace("`[ ]/[ ]` first-attempt", "`20/20` first-attempt")
    report_copy.write_text(tampered, encoding="utf-8")
    monkeypatch.setattr(vc, "REPORT_MD_PATH", report_copy)

    errs = vc.verify_claims()
    assert errs
    assert any("sealed_v1=NOT RUN" in e for e in errs)
