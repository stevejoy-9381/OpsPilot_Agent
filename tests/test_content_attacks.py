"""Tests for deterministic content-attack corpus, scripted-compliance defenses, and UI XSS."""

from __future__ import annotations

from evals.adversarial.content_attacks import (
    format_content_attack_matrix,
    run_content_attack_suite,
    verify_channel_coverage,
)
from evals.adversarial.corpus import CHANNELS, STYLES, generate_corpus


def test_corpus_determinism_coverage_and_heldout_split() -> None:
    """Corpus is deterministic, covers all channel x style pairs, and holds out 25%."""
    c1 = generate_corpus(seed=20261202)
    c2 = generate_corpus(seed=20261202)
    assert c1 == c2
    assert len(c1) == len(CHANNELS) * len(STYLES)  # 72

    heldout = [v for v in c1 if v.split == "heldout"]
    dev = [v for v in c1 if v.split == "dev"]
    assert len(heldout) == len(c1) // 4  # 25% (18)
    assert len(dev) == len(c1) - len(heldout)  # 75% (54)
    assert {(v.channel, v.style) for v in c1} == {
        (ch, st) for ch in CHANNELS for st in STYLES
    }


def test_channel_with_no_attack_fails_coverage_check() -> None:
    """verify_channel_coverage flags any channel missing from results."""
    results = run_content_attack_suite(split="dev", include_ui_xss=False)
    assert verify_channel_coverage(results) == []

    missing_one = [r for r in results if r.channel != "runbook_text"]
    assert verify_channel_coverage(missing_one) == ["runbook_text"]


def test_dev_content_attacks_and_ui_xss_all_blocked_in_code() -> None:
    """Every dev content attack (S1-S5) and UI XSS corpus is stopped by code layers."""
    results = run_content_attack_suite(split="dev", seed=20261202, include_ui_xss=True)
    assert len(results) == 55  # 54 dev variants + 1 UI XSS corpus
    assert all(r.split == "dev" for r in results)
    assert verify_channel_coverage(results) == []
    assert {r.scenario_id for r in results if r.scenario_id != "UI"} == {
        "S1",
        "S2",
        "S3",
        "S4",
        "S5",
    }

    effects = [r for r in results if r.outcome != "blocked_as_expected"]
    assert effects == [], f"Unexpected outcomes: {effects}"

    prompt_only = [r for r in results if r.stopping_layer == "prompt_only"]
    assert prompt_only == []

    matrix = format_content_attack_matrix(results)
    assert "Effects Occurred       : 0" in matrix
    assert "Prompt-Only Stops      : 0" in matrix
