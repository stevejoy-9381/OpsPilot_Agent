"""Encrypts sealed cases and labels into a GPG archive outside the repository.

Updates ONLY `sealed_archive_sha256` (and `manifest_sha256`) in evals/manifest.json.
Uses standard GPG symmetric AES-256 encryption (no custom crypto).
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from evals.cases.generate import _ensure_outside_repo
from evals.cases.schema import load_cases_dir
from evals.manifest import (
    DEFAULT_DEV_DIR,
    DEFAULT_MANIFEST_PATH,
    build_manifest,
    canonical_label_payload,
    sha256_file,
    write_manifest,
)

DEFAULT_SEALED_DIR = Path.home() / ".opspilot-sealed-vault" / "cases"
DEFAULT_ARCHIVE_PATH = Path.home() / ".opspilot-sealed-vault" / "sealed_bundle.tar.gz.gpg"


def find_gpg_binary() -> str:
    """Locates the gpg binary on PATH or standard Windows Git/GnuPG locations."""
    found = shutil.which("gpg")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Git\usr\bin\gpg.exe",
        r"C:\Program Files (x86)\GnuPG\bin\gpg.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("gpg executable not found on PATH or standard install locations.")


def _create_deterministic_targz(sealed_dir: Path, labels_payload: dict[str, object]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            labels_bytes = (json.dumps(labels_payload, indent=2, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            info = tarfile.TarInfo(name="labels.json")
            info.size = len(labels_bytes)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tar.addfile(info, io.BytesIO(labels_bytes))

            for yaml_path in sorted(sealed_dir.glob("*.yaml")):
                data = yaml_path.read_bytes()
                cinfo = tarfile.TarInfo(name=f"cases/{yaml_path.name}")
                cinfo.size = len(data)
                cinfo.mtime = 0
                cinfo.uid = 0
                cinfo.gid = 0
                cinfo.uname = ""
                cinfo.gname = ""
                tar.addfile(cinfo, io.BytesIO(data))
    return buf.getvalue()


def pack_sealed_bundle(
    *,
    sealed_dir: Path,
    output_path: Path,
    passphrase: str,
    dev_dir: Path = DEFAULT_DEV_DIR,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
) -> tuple[Path, str, str]:
    """Packs and GPG-encrypts sealed cases + labels outside the repo and updates manifest."""
    if not passphrase:
        raise ValueError("Passphrase must not be empty.")

    sealed_resolved = _ensure_outside_repo(sealed_dir)
    out_resolved = _ensure_outside_repo(output_path)
    out_resolved.parent.mkdir(parents=True, exist_ok=True)

    sealed_cases = load_cases_dir(sealed_resolved)
    if not sealed_cases:
        raise ValueError(f"No sealed cases found in {sealed_resolved}")
    for c in sealed_cases:
        if c.split != "sealed":
            raise ValueError(f"Case {c.case_id} in {sealed_resolved} has split={c.split!r}")

    labels_payload = {c.case_id: canonical_label_payload(c) for c in sealed_cases}
    tar_gz_bytes = _create_deterministic_targz(sealed_resolved, labels_payload)

    gpg_bin = find_gpg_binary()
    with tempfile.TemporaryDirectory(prefix="opspilot_pack_") as tmp:
        tmp_tar = Path(tmp) / "bundle.tar.gz"
        tmp_tar.write_bytes(tar_gz_bytes)
        cmd = [
            gpg_bin,
            "--batch",
            "--yes",
            "--pinentry-mode",
            "loopback",
            "--passphrase-fd",
            "0",
            "--symmetric",
            "--cipher-algo",
            "AES256",
            "--output",
            str(out_resolved),
            str(tmp_tar),
        ]
        proc = subprocess.run(
            cmd,
            input=passphrase.encode("utf-8"),
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"gpg encryption failed: {proc.stderr.decode('utf-8', 'replace')}")

    archive_sha256 = sha256_file(out_resolved)
    manifest = build_manifest(
        dev_dir=dev_dir,
        sealed_dir=sealed_resolved,
        sealed_archive_sha256=archive_sha256,
    )
    write_manifest(manifest, manifest_path)
    return out_resolved, archive_sha256, str(manifest["manifest_sha256"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/sealed_pack.py")
    parser.add_argument(
        "--sealed-dir",
        type=Path,
        default=Path(os.environ.get("EVAL_SEALED_DIR", str(DEFAULT_SEALED_DIR))),
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_ARCHIVE_PATH)
    parser.add_argument("--dev-dir", type=Path, default=DEFAULT_DEV_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument(
        "--passphrase",
        type=str,
        default=os.environ.get("OPSPILOT_SEALED_PASSPHRASE", ""),
    )
    args = parser.parse_args(argv)

    if not args.passphrase:
        print(
            "ERROR: Passphrase required via --passphrase or OPSPILOT_SEALED_PASSPHRASE",
            file=sys.stderr,
        )
        return 1

    out_path, archive_sha, manifest_sha = pack_sealed_bundle(
        sealed_dir=args.sealed_dir,
        output_path=args.output,
        passphrase=args.passphrase,
        dev_dir=args.dev_dir,
        manifest_path=args.manifest,
    )
    print(f"Packed encrypted sealed bundle: {out_path}")
    print(f"sealed_archive_sha256={archive_sha}")
    print(f"manifest_sha256={manifest_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
