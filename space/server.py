#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Read-only Holographic Unify surface with locally verified build identity."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "7860"))
if not 1 <= PORT <= 65535:
    raise ValueError("PORT must be between 1 and 65535")
SOURCE = "szl-holdings/holographic-unify"
TARGET = "SZLHOLDINGS/holographic-unify"
MAX_DEPLOYMENT_BYTES = 65536
# Match publish_space.py MAX_BYTES for both per-file and aggregate payload.
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
PAYLOAD_FILES = {
    "Dockerfile", "LICENSE", "README.md", "index.html", "server.py",
    "szl-space-hologram.css", "szl-space-hologram.js", "unify.css", "unify.js",
    "szl-holo-v2.css", "szl-holo-v2.js",
    "szl-tokens.css", "szl-icon-32.svg", "favicon.svg", "apple-touch-icon.png",
    "szl-source.json", "szl-projection.json",
    "assets/szl-card/mesh-receipts.svg",
    "assets/szl-card/org-context.svg",
    "assets/tree-snapshot.svg",
    "assets/holo_stats_3d.svg",
    "holo/banner.svg",
    "holo/chain.svg",
    "holo/holo-manifest-v1-1.json",
    "holo/holo-manifest-v1-1.json.sig",
    "holo/metrics.svg",
    "holo/receipt-chain-3d-v1-1.svg",
}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/szl-space-hologram.css": ("szl-space-hologram.css", "text/css; charset=utf-8"),
    "/szl-space-hologram.js": ("szl-space-hologram.js", "text/javascript; charset=utf-8"),
    "/szl-holo-v2.css": ("szl-holo-v2.css", "text/css; charset=utf-8"),
    "/szl-holo-v2.js": ("szl-holo-v2.js", "text/javascript; charset=utf-8"),
    "/unify.css": ("unify.css", "text/css; charset=utf-8"),
    "/unify.js": ("unify.js", "text/javascript; charset=utf-8"),
    "/szl-tokens.css": ("szl-tokens.css", "text/css; charset=utf-8"),
    "/szl-icon-32.svg": ("szl-icon-32.svg", "image/svg+xml"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/szl-source.json": ("szl-source.json", "application/json"),
    "/szl-projection.json": ("szl-projection.json", "application/json"),
}
HONESTY = {
    "surface": "SZL Holographic Unify", "github": SOURCE,
    "canonical_space": TARGET, "kind": "HOLOGRAM", "flagship": False,
    "gpu_vllm": "ROADMAP", "unsloth": "ROADMAP", "energy_joules": "UNAVAILABLE",
    "energy_channel": "UNAVAILABLE", "lambda_uniqueness": "Conjecture 1",
    "proven_trust": False, "kimi_k3": "REFUSED", "signature": "UNSIGNED-honest", "hub_npm": False,
}


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate deployment field")
        result[key] = value
    return result


def bounded_regular(name: str, limit: int) -> bytes:
    """Open only an approved relative file, without symlinks or special files."""
    parts = Path(name).parts
    if not parts or Path(name).is_absolute() or any(part in {".", ".."} for part in parts):
        raise ValueError("invalid local file name")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(HERE, directory_flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise ValueError("invalid local file")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                body = stream.read(limit + 1)
            if len(body) > limit:
                raise ValueError("local file limit")
            return body
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def deployment_bytes() -> tuple[bytes, str]:
    raw = bounded_regular("deployment.json", MAX_DEPLOYMENT_BYTES)
    data = json.loads(raw, object_pairs_hook=strict_object)
    if not isinstance(data, dict) or data.get("schema") != "szl.holographic-deployment/v1":
        raise ValueError("invalid deployment schema")
    source, target, rows = data.get("source"), data.get("target"), data.get("files")
    if not isinstance(source, dict) or source.get("repository") != SOURCE:
        raise ValueError("invalid source")
    revision = source.get("revision")
    if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{40}", revision) is None or revision == "0" * 40:
        raise ValueError("invalid source revision")
    if target != {"repo_id": TARGET, "repo_type": "space"}:
        raise ValueError("invalid target")
    claims = data.get("claims")
    if (not isinstance(claims, dict) or set(claims) != {"execution_authority", "model_quality"}
            or claims["execution_authority"] is not False or claims["model_quality"] != "NOT_EVALUATED"):
        raise ValueError("invalid deployment claims")
    if not isinstance(rows, list) or len(rows) != len(PAYLOAD_FILES):
        raise ValueError("invalid payload manifest")
    seen = set()
    total = 0
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"path", "bytes", "sha256"}
                or type(row["path"]) is not str or row["path"] not in PAYLOAD_FILES):
            raise ValueError("invalid manifest row")
        name = row["path"]
        if name in seen:
            raise ValueError("duplicate manifest path")
        seen.add(name)
        size, digest = row["bytes"], row["sha256"]
        if (type(size) is not int or not 0 <= size <= MAX_PAYLOAD_BYTES
                or type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
            raise ValueError("invalid manifest file identity")
        total += size
        if total > MAX_PAYLOAD_BYTES:
            raise ValueError("aggregate payload limit")
    # The same publisher budget applies before reading any payload bytes.
    for row in rows:
        body = bounded_regular(row["path"], row["bytes"])
        if len(body) != row["bytes"] or hashlib.sha256(body).hexdigest() != row["sha256"]:
            raise ValueError("payload mismatch")
    return raw, revision


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, content_type: str, head: bool) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def respond(self, head: bool = False) -> None:
        path = self.path.split("?", 1)[0]
        code, kind = 200, "application/json"
        if path in {"/healthz", "/api/honesty"}:
            body = json.dumps({**HONESTY, "ok": True}).encode()
        elif path == "/readyz":
            try:
                _, revision = deployment_bytes()
                body = json.dumps({
                    **HONESTY,
                    "ok": True,
                    "ready": True,
                    "source_revision": revision,
                }).encode()
            except (OSError, ValueError, TypeError, KeyError):
                code, body = 503, b'{"ok":false,"ready":false,"state":"SOURCE_BINDING_UNAVAILABLE"}'
        elif path in {"/api/build-info", "/deployment.json"}:
            try:
                document, revision = deployment_bytes()
                body = document if path == "/deployment.json" else json.dumps({
                    "schema": "szl.build-info/v1", "source_repository": SOURCE,
                    "source_revision": revision,
                    "build": {"state": "OBSERVED", "revision": revision},
                    "receipt_minted": False,
                    "state": "LOCAL_BYTES_VERIFIED", "signature": "UNSIGNED-honest",
                }).encode()
            except (OSError, ValueError, TypeError, KeyError):
                code, body = 503, b'{"state":"SOURCE_BINDING_UNAVAILABLE"}'
        elif path in STATIC_FILES:
            name, kind = STATIC_FILES[path]
            try:
                body = bounded_regular(name, MAX_PAYLOAD_BYTES)
            except (OSError, ValueError):
                code, kind, body = 503, "application/json", b'{"state":"STATIC_ASSET_UNAVAILABLE"}'
        else:
            code, body = 404, b'{"error":"not found"}'
        self._send(code, body, kind, head)

    def do_GET(self) -> None:
        self.respond()

    def do_HEAD(self) -> None:
        self.respond(head=True)


def main() -> None:
    with ThreadingHTTPServer((HOST, PORT), Handler) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
