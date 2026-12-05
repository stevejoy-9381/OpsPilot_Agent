"""Offline unit tests for split manifest determinism, sealed custody, and grep gate."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from evals.cases.generate import generate_cases, write_cases_to_dir
from evals.manifest import (
    REPO_ROOT,
    build_manifest,
    canonical_label_payload,
    compute_manifest_sha256,
    load_manifest,
    write_manifest,
)
from scripts.check_no_sealed_leak import scan_repo_for_sealed_leaks
from scripts.sealed_pack import pack_sealed_bundle
from scripts.sealed_unpack import (
    CustodyIntegrityError,
    PreRegistrationMissingError,
    unpack_sealed_bundle,
)


def _setup_temp_splits(tmp_path: Path) -> tuple[Path, Path]:
    dev_cases, sealed_cases = generate_cases()
    dev_dir = tmp_path / "dev"
    sealed_dir = tmp_path / "sealed_ext"
    write_cases_to_dir(dev_cases, dev_dir)
    write_cases_to_dir(sealed_cases, sealed_dir)
    return dev_dir, sealed_dir


def test_manifest_determinism_and_sealed_redaction(tmp_path: Path) -> None:
    dev_dir, sealed_dir = _setup_temp_splits(tmp_path)
    m1 = build_manifest(
        dev_dir=dev_dir,
        sealed_dir=sealed_dir,
        sealed_archive_sha256="0" * 64,
        generator_git_sha="deadbeef",
    )
    m2 = build_manifest(
        dev_dir=dev_dir,
        sealed_dir=sealed_dir,
        sealed_archive_sha256="0" * 64,
        generator_git_sha="deadbeef",
    )

    assert m1 == m2
    assert m1["manifest_sha256"] == compute_manifest_sha256(m1)
    assert m1["dev_count"] == 40
    assert m1["sealed_count"] == 20
    assert m1["case_count"] == 60

    sealed_entries = [e for e in m1["cases"] if e["split"] == "sealed"]
    assert len(sealed_entries) == 20
    for entry in sealed_entries:
        assert set(entry.keys()) == {
            "case_id",
            "split",
            "template_id_hash",
            "label_sha256",
            "case_sha256",
        }


def test_pack_unpack_prereg_refusal_tamper_and_access_log(tmp_path: Path) -> None:
    dev_dir, sealed_dir = _setup_temp_splits(tmp_path)
    archive_path = tmp_path / "vault" / "sealed_bundle.tar.gz.gpg"
    manifest_path = tmp_path / "manifest.json"
    prereg_path = tmp_path / "preregistration.json"
    access_log = tmp_path / "vault" / "access.log"
    passphrase = "test-custody-passphrase"

    _, archive_sha, _ = pack_sealed_bundle(
        sealed_dir=sealed_dir,
        output_path=archive_path,
        passphrase=passphrase,
        dev_dir=dev_dir,
        manifest_path=manifest_path,
    )
    assert archive_path.is_file()
    manifest = load_manifest(manifest_path)
    assert manifest["sealed_archive_sha256"] == archive_sha

    # 1. Unpack refuses before pre-registration exists
    with pytest.raises(PreRegistrationMissingError, match="REFUSED: pre-registration file"):
        unpack_sealed_bundle(
            archive_path=archive_path,
            passphrase=passphrase,
            manifest_path=manifest_path,
            prereg_path=prereg_path,
            access_log_path=access_log,
        )
    assert not access_log.exists()

    # 2. Create pre-registration file -> unpack succeeds and writes access log
    prereg_path.write_text('{"frozen": true}\n', encoding="utf-8")
    unpacked_dir = unpack_sealed_bundle(
        archive_path=archive_path,
        passphrase=passphrase,
        manifest_path=manifest_path,
        prereg_path=prereg_path,
        access_log_path=access_log,
    )
    try:
        assert (unpacked_dir / "labels.json").is_file()
        assert len(list((unpacked_dir / "cases").glob("*.yaml"))) == 20
    finally:
        shutil.rmtree(unpacked_dir, ignore_errors=True)

    log_lines = access_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(log_lines) == 1
    log_obj = json.loads(log_lines[0])
    assert log_obj["case_count"] == 20
    assert "prereg_sha256" in log_obj
    assert log_obj["manifest_sha256"] == manifest["manifest_sha256"]

    # 3. Tampered label detected (modify label_sha256 in manifest + recompute top-level hash)
    tampered_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in tampered_manifest["cases"]:
        if entry["split"] == "sealed":
            entry["label_sha256"] = "f" * 64
            break
    tampered_manifest["manifest_sha256"] = compute_manifest_sha256(tampered_manifest)
    write_manifest(tampered_manifest, manifest_path)

    with pytest.raises(CustodyIntegrityError, match="Tampered label detected"):
        unpack_sealed_bundle(
            archive_path=archive_path,
            passphrase=passphrase,
            manifest_path=manifest_path,
            prereg_path=prereg_path,
            access_log_path=access_log,
        )


def test_repo_grep_gate_detects_planted_sealed_id_and_preimage(tmp_path: Path) -> None:
    dev_dir, sealed_dir = _setup_temp_splits(tmp_path)
    repo_sim = tmp_path / "repo"
    (repo_sim / "evals").mkdir(parents=True)
    manifest_path = repo_sim / "evals" / "manifest.json"

    manifest = build_manifest(dev_dir=dev_dir, sealed_dir=sealed_dir)
    write_manifest(manifest, manifest_path)

    # Clean repo sim passes
    assert scan_repo_for_sealed_leaks(root=repo_sim, manifest_path=manifest_path) == []

    # Plant a sealed case_id
    sealed_entry = next(e for e in manifest["cases"] if e["split"] == "sealed")
    leaked_file = repo_sim / "notes.txt"
    leaked_file.write_text(f"Accidentally pasted {sealed_entry['case_id']}\n", encoding="utf-8")

    violations = scan_repo_for_sealed_leaks(root=repo_sim, manifest_path=manifest_path)
    assert len(violations) == 1
    assert sealed_entry["case_id"] in violations[0]

    # Remove ID leak, plant a sealed label preimage JSON
    leaked_file.unlink()
    _, sealed_cases = generate_cases()
    preimage_file = repo_sim / "leaked_label.json"
    preimage_file.write_text(
        json.dumps(canonical_label_payload(sealed_cases[0])),
        encoding="utf-8",
    )
    violations_preimage = scan_repo_for_sealed_leaks(root=repo_sim, manifest_path=manifest_path)
    assert any("preimage" in v for v in violations_preimage)


def test_sealed_files_never_appear_in_git_status() -> None:
    out = subprocess.check_output(
        ["git", "status", "--porcelain"],
        cwd=REPO_ROOT,
        text=True,
    )
    for line in out.splitlines():
        assert ".gpg" not in line
        assert ".age" not in line
        assert "sealed_bundle" not in line
        assert "sealed_labels" not in line
        assert "evals/cases/sealed" not in line
        assert ".opspilot-sealed-vault" not in line
