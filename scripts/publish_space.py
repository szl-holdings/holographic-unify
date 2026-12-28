#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Atomic publication to an existing target with exact source and byte readback.

No repository creation, visibility change, file deletion, target override, or
implicit Constellation migration. Unit tests inject a provider; live acceptance
requires the real provider revision and the exact served deployment document.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "space"
SOURCE_REPOSITORY = "szl-holdings/holographic-unify"
SPACE_ID = "SZLHOLDINGS/holographic-unify"
ORIGIN = "https://szlholdings-holographic-unify.hf.space"
REVIEWED_CARD_REVISION = "149608c2fc95816162d5ad32a2196762830f5464"
REVIEWED_CARD_README_SHA256 = "1e64067c6e9d7d1d3f308fd8e201c1db30b11d6a9c3addfd971e1c1135046a1b"
CARD_OVERLAY_FILES = frozenset({
    "assets/holo_stats_3d.svg",
    "holo/banner.svg",
    "holo/chain.svg",
    "holo/holo-manifest-v1-1.json",
    "holo/holo-manifest-v1-1.json.sig",
    "holo/metrics.svg",
    "holo/receipt-chain-3d-v1-1.svg",
})
PAYLOAD_FILES = frozenset({
    "Dockerfile", "LICENSE", "README.md", "index.html", "server.py",
    "szl-space-hologram.css", "szl-space-hologram.js", "unify.css", "unify.js",
    "szl-holo-v2.css", "szl-holo-v2.js",
    "szl-tokens.css", "szl-icon-32.svg", "favicon.svg", "apple-touch-icon.png",
    "szl-source.json", "szl-projection.json",
    "assets/szl-card/mesh-receipts.svg",
    "assets/szl-card/org-context.svg",
    "assets/tree-snapshot.svg",
}) | CARD_OVERLAY_FILES
SHA40 = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 8 * 1024 * 1024


class PublicationError(RuntimeError):
    """Bounded code-only failure; never include credential/provider response text."""


def require(ok: bool, code: str) -> None:
    if not ok:
        raise PublicationError(code)


def exact_sha(value: Any) -> str:
    require(isinstance(value, str) and SHA40.fullmatch(value) is not None and value != "0" * 40, "INVALID_REVISION")
    return value


def encoded(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def git(*args: str) -> str:
    try:
        p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                           text=True, timeout=30, check=True)
        require(len(p.stdout) <= 65536, "GIT_RESPONSE_LIMIT")
        return p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise PublicationError("GIT_UNAVAILABLE") from None


def exact_main() -> str:
    require(not git("status", "--porcelain", "--untracked-files=normal"), "DIRTY_SOURCE")
    origin = git("remote", "get-url", "origin")
    require(origin in {f"https://github.com/{SOURCE_REPOSITORY}",
                       f"https://github.com/{SOURCE_REPOSITORY}.git",
                       f"git@github.com:{SOURCE_REPOSITORY}.git"}, "WRONG_ORIGIN")
    local = exact_sha(git("rev-parse", "HEAD"))
    if os.getenv("GITHUB_ACTIONS") == "true":
        require(os.getenv("GITHUB_REPOSITORY") == SOURCE_REPOSITORY, "WRONG_REPOSITORY")
        require(os.getenv("GITHUB_REF") == "refs/heads/main", "WRONG_REF")
        require(os.getenv("GITHUB_EVENT_NAME") in {"push", "workflow_dispatch"}, "WRONG_EVENT")
        require(exact_sha(os.getenv("GITHUB_SHA")) == local, "EVENT_SOURCE_MISMATCH")
    else:
        require(git("branch", "--show-current") == "main", "LOCAL_MAIN_REQUIRED")
    remote = git("ls-remote", "--exit-code", "origin", "refs/heads/main").split()
    require(len(remote) == 2 and remote[1] == "refs/heads/main", "INVALID_REMOTE_REF")
    require(exact_sha(remote[0]) == local, "STALE_SOURCE")
    return local


def payload(source: str) -> dict[str, bytes]:
    exact_sha(source)
    entries = list(SPACE.rglob("*"))
    require(all(not p.is_symlink() and (p.is_file() or p.is_dir()) for p in entries),
            "NONREGULAR_PAYLOAD")
    sources = {p.relative_to(SPACE).as_posix(): p for p in entries if p.is_file()}
    require(set(sources) == PAYLOAD_FILES, "UNEXPECTED_LOCAL_PAYLOAD")
    require(all(p.stat().st_size <= MAX_BYTES for p in sources.values()), "PAYLOAD_SIZE_LIMIT")
    files = {name: path.read_bytes() for name, path in sources.items()}
    require(sum(map(len, files.values())) <= MAX_BYTES, "PAYLOAD_SIZE_LIMIT")
    manifest = {
        "schema": "szl.holographic-deployment/v1",
        "source": {"repository": SOURCE_REPOSITORY, "revision": source},
        "target": {"repo_id": SPACE_ID, "repo_type": "space"},
        "files": [{"path": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                  for n, b in sorted(files.items())],
        "claims": {"model_quality": "NOT_EVALUATED", "execution_authority": False},
    }
    files["deployment.json"] = encoded(manifest)
    return files


def write_receipt(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "RECEIPT_SYMLINK")
    body = dict(value)
    body["receipt_sha256"] = hashlib.sha256(encoded(body)).hexdigest()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as f:
            temporary = Path(f.name)
            f.write(encoded(body))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PublicationError("RUNTIME_REDIRECT_REFUSED")


def runtime_get(path: str) -> bytes:
    require(path in {"/", "/deployment.json", "/healthz"}, "INVALID_RUNTIME_PATH")
    req = urllib.request.Request(ORIGIN + path,
        headers={"User-Agent": "SZL-Exact-Publisher/2", "Cache-Control": "no-cache"})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as r:
        body = r.read(MAX_BYTES + 1)
    require(len(body) <= MAX_BYTES, "RUNTIME_SIZE_LIMIT")
    return body


def guard_card_readback(existing: set[str], parent: str, files: dict[str, bytes],
                        download: Callable[[str, str], bytes]) -> None:
    """Preserve out-of-band card edits between review and a source-owned publish."""
    if not existing.intersection(CARD_OVERLAY_FILES) and "deployment.json" not in existing:
        return
    protected = CARD_OVERLAY_FILES | {"README.md"}
    require(protected <= existing, "PARTIAL_PROVIDER_CARD")
    current = {name: download(name, parent) for name in sorted(protected)}
    changed = {name for name in protected if current[name] != files[name]}
    if not changed:
        return
    # The initial adoption corrects the public card while retaining its historical artwork.
    if (parent == REVIEWED_CARD_REVISION and changed == {"README.md"}
            and hashlib.sha256(current["README.md"]).hexdigest() == REVIEWED_CARD_README_SHA256):
        return
    # A source edit can replace bytes last attested by the preceding publisher.
    # An unbound provider edit needs adoption from its new immutable revision.
    require("deployment.json" in existing, "UNBOUND_PROVIDER_CARD_EDIT")
    raw = download("deployment.json", parent)
    require(len(raw) <= 65536, "UNBOUND_PROVIDER_CARD_EDIT")
    try:
        deployment = json.loads(raw)
        rows = deployment["files"]
        bound = {row["path"]: row["sha256"] for row in rows}
        valid = (deployment["schema"] == "szl.holographic-deployment/v1"
                 and deployment["source"]["repository"] == SOURCE_REPOSITORY
                 and deployment["target"] == {"repo_id": SPACE_ID, "repo_type": "space"}
                 and len(rows) == len(bound) and protected <= bound.keys())
    except (KeyError, TypeError, ValueError):
        valid = False
    require(valid and all(hashlib.sha256(current[n]).hexdigest() == bound[n] for n in changed),
            "UNBOUND_PROVIDER_CARD_EDIT")


def publication(api: Any, download: Callable[[str, str], bytes], add: Callable[..., Any],
                files: dict[str, bytes], source: str, receipt: dict[str, Any],
                persist: Callable[[], None], fresh: Callable[[], str],
                read: Callable[[str], bytes] = runtime_get, timeout: float = 1200,
                sleep: Callable[[float], None] = time.sleep) -> None:
    """Provider calls are injectable so admission/failure behavior is testable offline."""
    info = api.space_info(SPACE_ID)
    require(getattr(info, "id", None) == SPACE_ID, "WRONG_PROVIDER_TARGET")
    require(getattr(info, "sdk", None) == "docker", "TARGET_SDK_MISMATCH")
    parent = exact_sha(info.sha)
    existing = set(api.list_repo_files(SPACE_ID, repo_type="space", revision=parent))
    require(existing <= set(files) | {".gitattributes"}, "UNOWNED_PROVIDER_FILES")
    guard_card_readback(existing, parent, files, download)
    if ".gitattributes" in existing:
        attributes = download(".gitattributes", parent)
        require(isinstance(attributes, bytes) and len(attributes) <= 65536, "ATTRIBUTES_LIMIT")
        files[".gitattributes"] = attributes  # Preserve; never delete provider metadata.
    require(fresh() == source, "SOURCE_MOVED_BEFORE_COMMIT")
    operations = [add(path_in_repo=n, path_or_fileobj=b) for n, b in sorted(files.items())]
    receipt.update(status="COMMIT_ATTEMPTED", parent_revision=parent)
    persist()  # A timeout during commit means outcome unknown, not proof of no write.
    result = api.create_commit(repo_id=SPACE_ID, repo_type="space", revision="main",
        parent_commit=parent, operations=operations, num_threads=2,
        commit_message=f"deploy: exact source {source}")
    revision = exact_sha(result.oid)
    receipt.update(provider_revision=revision, status="PROVIDER_COMMITTED")
    persist()
    observed = set(api.list_repo_files(SPACE_ID, repo_type="space", revision=revision))
    require(observed == set(files), "PROVIDER_FILE_SET_MISMATCH")
    for name, body in files.items():
        require(download(name, revision) == body, "PROVIDER_BYTES_MISMATCH")
    receipt.update(status="PROVIDER_VERIFIED", exact_bytes=True)
    persist()

    def note(stage: str | None, runtime_sha: str | None) -> None:
        if stage is not None:
            receipt["runtime_stage"] = stage
        if runtime_sha is not None:
            receipt["runtime_sha"] = runtime_sha

    wait_for_runtime(api, revision, files, source, fresh, read, timeout, sleep, note)
    receipt.update(status="RUNTIME_VERIFIED", runtime_revision=revision)
    persist()


def runtime_mapping(runtime: Any) -> Mapping[str, Any]:
    if runtime is None:
        return {}
    if not isinstance(runtime, Mapping):
        # The pinned Hub client exposes SpaceRuntime, not a dictionary.
        runtime = getattr(runtime, "raw", None)
    require(isinstance(runtime, Mapping), "INVALID_PROVIDER_RUNTIME")
    return runtime


def observed_token(value: Any, pattern: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def wait_for_runtime(api: Any, revision: str, files: Mapping[str, bytes], source: str,
                     fresh: Callable[[], str], read: Callable[[str], bytes],
                     timeout: float, sleep: Callable[[float], None],
                     note: Callable[[str | None, str | None], None] = lambda *_: None) -> None:
    """Wait until this provider revision is running and serving its own bytes.

    BUILD_ERROR and RUNTIME_ERROR are fatal only when the runtime sha is the
    revision just committed. PAUSED and STOPPED are the slept or restarting
    factory state (cpu-basic gc), including when the repo sha has already moved,
    and a previous revision's terminal stage is not evidence against this one.
    Neither becomes a successful release: the loop still requires RUNNING plus
    the served bytes, and the deadline remains a hard failure.
    """
    deadline = time.monotonic() + timeout
    stage_token = re.compile(r"[A-Z0-9_]{1,40}")
    while time.monotonic() < deadline:
        info = api.space_info(SPACE_ID)
        require(exact_sha(info.sha) == revision, "PROVIDER_SUPERSEDED")
        runtime = runtime_mapping(info.runtime)
        stage = observed_token(runtime.get("stage"), stage_token)
        runtime_sha = observed_token(runtime.get("sha"), SHA40)
        note(stage, runtime_sha)
        if runtime_sha == revision and stage in {"BUILD_ERROR", "RUNTIME_ERROR"}:
            raise PublicationError("RUNTIME_TERMINAL")
        if stage == "RUNNING" and runtime_sha == revision:
            try:
                require(read("/") == files["index.html"], "RUNTIME_ROOT_MISMATCH")
                require(read("/deployment.json") == files["deployment.json"], "RUNTIME_SOURCE_MISMATCH")
                health = json.loads(read("/healthz"))
                require(health.get("ok") is True and health.get("github") == SOURCE_REPOSITORY
                        and health.get("canonical_space") == SPACE_ID, "RUNTIME_HEALTH_MISMATCH")
            except PublicationError as exc:
                # The expected revision can be RUNNING while its edge still serves
                # previous bytes; retry only known readback mismatches, not policy
                # failures such as RUNTIME_REDIRECT_REFUSED.
                if str(exc) not in {
                    "RUNTIME_ROOT_MISMATCH", "RUNTIME_SOURCE_MISMATCH",
                    "RUNTIME_HEALTH_MISMATCH",
                }:
                    raise
                sleep(min(2, max(0, deadline - time.monotonic())))
                continue
            except (OSError, ValueError):
                sleep(min(2, max(0, deadline - time.monotonic())))
                continue
            require(fresh() == source, "SOURCE_SUPERSEDED_AFTER_PUBLICATION")
            require(api.space_info(SPACE_ID).sha == revision, "PROVIDER_SUPERSEDED")
            return
        sleep(min(2, max(0, deadline - time.monotonic())))
    raise PublicationError("RUNTIME_TIMEOUT")


def failure_evidence(exc: Exception, phase: str) -> dict[str, Any]:
    """Separate preflight refusal, ambiguous write and post-write readback failure."""
    evidence: dict[str, Any] = {
        "failed_phase": phase,
        "error_code": str(exc) if isinstance(exc, PublicationError) else "PUBLICATION_ERROR",
        "commit_outcome": "NOT_ATTEMPTED",
    }
    if phase == "COMMIT_ATTEMPTED":
        evidence["commit_outcome"] = "UNKNOWN"
    elif phase in {"PROVIDER_COMMITTED", "PROVIDER_VERIFIED", "RUNTIME_VERIFIED"}:
        evidence["commit_outcome"] = "COMMITTED"
    if not isinstance(exc, PublicationError):
        # A response with a 4xx/5xx status may be falsey. Never serialize its
        # request, headers, URL, body, exception text or arbitrary class name.
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        if type(status) is int and 400 <= status <= 599:
            evidence["http_status"] = status
            evidence["error_code"] = "PROVIDER_HTTP_ERROR"
        elif isinstance(exc, TimeoutError):
            evidence["error_code"] = "PUBLICATION_TIMEOUT"
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--timeout", type=float, default=1200)
    args = parser.parse_args()
    receipt_path = Path(os.getenv("RUNNER_TEMP", tempfile.gettempdir())) / "szl-holographic-receipt.json"
    receipt: dict[str, Any] = {"schema": "szl.holographic-publish/v2",
        "source_repository": SOURCE_REPOSITORY, "space": SPACE_ID,
        "status": "ADMISSION_STARTED", "secret_values_recorded": False}
    def persist() -> None:
        write_receipt(receipt_path, receipt)
    try:
        require(0 < args.timeout <= 1200, "INVALID_TIMEOUT")
        # One committed writer per Hub asset: provider writes run only inside
        # .github/workflows/deploy-hf-space.yml (push to main or manual dispatch),
        # never from a workstation. A local run without --apply stays a dry run.
        require(not args.apply or os.getenv("GITHUB_ACTIONS") == "true",
                "APPLY_REQUIRES_COMMITTED_WORKFLOW")
        source = exact_main()
        receipt["source_revision"] = source
        files = payload(source)
        receipt["payload_sha256"] = hashlib.sha256(encoded(
            {n: hashlib.sha256(b).hexdigest() for n, b in sorted(files.items())})).hexdigest()
        if not args.apply:
            receipt["status"] = "DRY_RUN_NO_PROVIDER_CALLS"
        else:
            token = os.getenv("HF_TOKEN")
            require(bool(token), "PUBLISHER_CREDENTIAL_UNAVAILABLE")
            from huggingface_hub import HfApi, CommitOperationAdd, hf_hub_download
            api = HfApi(token=token)
            receipt["status"] = "IDENTITY_CHECK"
            identity = api.whoami()
            orgs = identity.get("orgs") or []
            require(any(isinstance(o, dict) and o.get("name") == "SZLHOLDINGS"
                        for o in orgs), "PUBLISHER_ORGANIZATION_MISMATCH")
            def download(name: str, rev: str) -> bytes:
                path = hf_hub_download(SPACE_ID, name, repo_type="space", revision=rev, token=token)
                p = Path(path)
                require(p.stat().st_size <= MAX_BYTES, "PROVIDER_SIZE_LIMIT")
                return p.read_bytes()
            receipt["status"] = "TARGET_PREFLIGHT"
            publication(api, download, CommitOperationAdd, files, source, receipt,
                        persist, exact_main, timeout=args.timeout)
        persist()
        print(json.dumps({"status": receipt["status"], "receipt_path": str(receipt_path)}))
        return 0
    except Exception as exc:
        failure = failure_evidence(exc, receipt["status"])
        receipt.update(status="FAILED", **failure)
        persist()
        summary = {"status": "FAILED", **failure, "receipt_path": str(receipt_path)}
        if "runtime_stage" in receipt:
            summary["runtime_stage"] = receipt["runtime_stage"]
        print(json.dumps(summary))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
