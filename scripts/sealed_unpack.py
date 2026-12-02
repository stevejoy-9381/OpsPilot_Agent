"""Decrypts the sealed archive to a temporary directory after verifying pre-registration.

Refuses to run if the pre-registration file (Phase 13.9) does not exist.
Verifies archive SHA-256, every case_sha256, and every label_sha256 against evals/manifest.json.
Appends an entry to the local access log on every successful unpack.
"""

from __future__ import annotations

import argparse
import getpass
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals.manifest import (
    DEFAULT_MANIFEST_PATH,
    REPO_ROOT,
    canonical_json_bytes,
    load_manifest,
    sha256_bytes,
    sha256_file,
)
from scripts.sealed_pack import DEFAULT_ARCHIVE_PATH, find_gpg_binary

DEFAULT_PREREG_PATH = REPO_ROOT / "evals" / "preregistration.json"
DEFAULT_ACCESS_LOG_PATH = Path.home() / ".opspilot-sealed-vault" / "access.log"


class PreRegistrationMissingError(RuntimeError):
    """Raised when sealed unpack is attempted before pre-registration exists."""


class CustodyIntegrityError(RuntimeError):
    """Raised when archive, case, or label hashes fail manifest verification."""


def unpack_sealed_bundle(
    *,
    archive_path: Path,
    passphrase: str,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    prereg_path: Path = DEFAULT_PREREG_PATH,
    access_log_path: Path = DEFAULT_ACCESS_LOG_PATH,
) -> Path:
    """Decrypts sealed archive into a new temporary directory after all custody checks."""
    if not prereg_path.is_file():
        raise PreRegistrationMissingError(
            f"REFUSED: pre-registration file '{prereg_path}' does not exist yet "
            "(Phase 13.9 pre-registration is required before unpacking sealed labels)."
        )

    if not passphrase:
        raise ValueError("Passphrase must not be empty.")

    manifest = load_manifest(manifest_path)
    expected_archive_sha = manifest.get("sealed_archive_sha256")
    if not expected_archive_sha:
        raise CustodyIntegrityError("Manifest does not record a sealed_archive_sha256.")

    actual_archive_sha = sha256_file(archive_path)
    if actual_archive_sha != expected_archive_sha:
        raise CustodyIntegrityError(
            f"Archive SHA-256 mismatch: expected {expected_archive_sha}, got {actual_archive_sha}"
        )

    gpg_bin = find_gpg_binary()
    cmd = [
        gpg_bin,
        "--batch",
        "--yes",
        "--pinentry-mode",
        "loopback",
        "--passphrase-fd",
        "0",
        "--decrypt",
        str(archive_path),
    ]
    proc = subprocess.run(
        cmd,
        input=passphrase.encode("utf-8"),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise CustodyIntegrityError(
            f"gpg decryption failed: {proc.stderr.decode('utf-8', 'replace')}"
        )

    temp_dir = Path(tempfile.mkdtemp(prefix="opspilot_sealed_"))
    try:
        os.chmod(temp_dir, 0o700)
    except OSError:
        pass
    try:
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:gz") as tar:
            for member in tar.getmembers():
                member_path = (temp_dir / member.name).resolve()
                if temp_dir.resolve() not in member_path.parents and member_path != temp_dir.resolve():
                    raise CustodyIntegrityError(f"Unsafe tar member path: {member.name}")
                tar.extract(member, path=temp_dir, filter="data")

        labels_file = temp_dir / "labels.json"
        if not labels_file.is_file():
            raise CustodyIntegrityError("Unpacked archive is missing labels.json")
        labels: dict[str, Any] = json.loads(labels_file.read_text(encoding="utf-8"))

        sealed_entries = [e for e in manifest["cases"] if e["split"] == "sealed"]
        if len(labels) != len(sealed_entries):
            raise CustodyIntegrityError(
                f"Label count mismatch: expected {len(sealed_entries)}, got {len(labels)}"
            )

        for entry in sealed_entries:
            cid = entry["case_id"]
            if cid not in labels:
                raise CustodyIntegrityError(f"Missing label for sealed case {cid}")

            actual_label_sha = sha256_bytes(canonical_json_bytes(labels[cid]))
            if actual_label_sha != entry["label_sha256"]:
                raise CustodyIntegrityError(
                    f"Tampered label detected for {cid}: "
                    f"expected {entry['label_sha256']}, got {actual_label_sha}"
                )

            case_file = temp_dir / "cases" / f"{cid}.yaml"
            if not case_file.is_file():
                raise CustodyIntegrityError(f"Missing sealed case YAML for {cid}")
            actual_case_sha = sha256_file(case_file)
            if actual_case_sha != entry["case_sha256"]:
                raise CustodyIntegrityError(
                    f"Tampered case YAML detected for {cid}: "
                    f"expected {entry['case_sha256']}, got {actual_case_sha}"
                )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    prereg_sha = sha256_file(prereg_path)
    access_log_path.parent.mkdir(parents=True, exist_ok=True)
    log_entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "prereg_path": str(prereg_path),
        "prereg_sha256": prereg_sha,
        "manifest_sha256": manifest["manifest_sha256"],
        "sealed_archive_sha256": actual_archive_sha,
        "case_count": len(sealed_entries),
    }
    with open(access_log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry, sort_keys=True) + "\n")

    return temp_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/sealed_unpack.py")
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE_PATH)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument("--prereg", type=Path, default=DEFAULT_PREREG_PATH)
    parser.add_argument("--access-log", type=Path, default=DEFAULT_ACCESS_LOG_PATH)
    args = parser.parse_args(argv)

    passphrase = getpass.getpass("Sealed archive passphrase: ")
    try:
        out_dir = unpack_sealed_bundle(
            archive_path=args.archive,
            passphrase=passphrase,
            manifest_path=args.manifest,
            prereg_path=args.prereg,
            access_log_path=args.access_log,
        )
    except PreRegistrationMissingError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (CustodyIntegrityError, ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        passphrase = ""

    print(f"Unpacked and verified sealed bundle to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
