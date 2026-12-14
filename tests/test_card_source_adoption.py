# SPDX-License-Identifier: Apache-2.0
"""Provider bytes adopted from SZLHOLDINGS/holographic-unify at HF_REVISION."""
import hashlib
import json
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
publisher = runpy.run_path(str(ROOT / "scripts" / "publish_space.py"))
HF_REVISION = "149608c2fc95816162d5ad32a2196762830f5464"
EXACT = {
    "assets/holo_stats_3d.svg": "fd6dfb931d466fd19fcc33e18c74a23e4f7126952d73abf2737ed721723d7693",
    "holo/banner.svg": "d3713be8842845c83b6f7a65fa8553926854d8cffbc172e1226a40ed3d8fca7d",
    "holo/chain.svg": "f4ac9f26ed1be4c81d7e1eba2083e2ffe5b4bd0a2133f4f37e11998e1a438f70",
    "holo/holo-manifest-v1-1.json": "8d2aae8cb3048d4f52a8d30424d73994bd80f4a2169ea279dcab09ba6885ad8e",
    "holo/holo-manifest-v1-1.json.sig": "1312cc0949c1b39f281e80a8efdda2091c0bab54278701905ca656d04b072927",
    "holo/metrics.svg": "45a8b5195602472710074b87cd34c5508fc3d57cdf349c46d069c7288cc841a7",
    "holo/receipt-chain-3d-v1-1.svg": "3eb044c3b61f52cadb494326d94da9daf88c7032d1371f2f58bd7f912b5b647a"
}


class CardAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.files = publisher["payload"]("a" * 40)
        self.provider = dict(self.files)
        self.names = set(self.files)
        self.error = publisher["PublicationError"]

    def guard(self):
        publisher["guard_card_readback"](self.names, HF_REVISION, self.files,
                                         lambda name, rev: self.provider[name])

    def test_exact_overlay_and_immutable_source(self):
        self.assertEqual(set(EXACT), publisher["CARD_OVERLAY_FILES"])
        for path, digest in EXACT.items():
            with self.subTest(path=path):
                self.assertEqual(hashlib.sha256(self.files[path]).hexdigest(), digest)

    def test_first_adoption_preserves_existing_bytes(self):
        del self.provider["deployment.json"]
        self.guard()

    def test_reviewed_readme_correction_only_at_exact_provider_revision(self):
        archived = ROOT / "tests" / "fixtures" / "holo-card-149608c" / "README.md"
        self.provider["README.md"] = archived.read_bytes()
        del self.provider["deployment.json"]
        self.names.remove("deployment.json")
        self.guard()
        with self.assertRaisesRegex(self.error, "UNBOUND_PROVIDER_CARD_EDIT"):
            publisher["guard_card_readback"](self.names, "b" * 40, self.files,
                                             lambda name, rev: self.provider[name])
        self.provider["holo/banner.svg"] += b"new provider artwork"
        with self.assertRaisesRegex(self.error, "UNBOUND_PROVIDER_CARD_EDIT"):
            self.guard()

    def test_source_card_counts_regular_files_and_directories(self):
        manifest = json.loads(self.files["holo/holo-manifest-v1-1.json"])
        entries = manifest["artifacts"]
        directories = {p for p in entries if any(q.startswith(p + "/") for q in entries)}
        files = set(entries) - directories
        self.assertEqual((len(files), len(directories)), (18, 2))
        self.assertEqual(sum(p.endswith((".png", ".svg")) for p in files), 5)
        self.assertIn(b"18 files and two directories", self.files["README.md"])
        self.assertIn(b"18 files", self.files["assets/tree-snapshot.svg"])

    def test_later_edit_to_readme_or_svg_fails_before_write(self):
        for name in ("README.md", "holo/banner.svg"):
            with self.subTest(name=name):
                self.provider[name] += b"provider edit"
                with self.assertRaisesRegex(self.error, "UNBOUND_PROVIDER_CARD_EDIT"):
                    self.guard()
                self.provider[name] = self.files[name]

    def test_legacy_deployment_cannot_vouch_for_later_card_edit(self):
        deployment = json.loads(self.provider["deployment.json"])
        deployment["files"] = [r for r in deployment["files"] if r["path"] not in EXACT]
        self.provider["deployment.json"] = json.dumps(deployment).encode()
        self.provider["README.md"] += b"provider edit"
        with self.assertRaisesRegex(self.error, "UNBOUND_PROVIDER_CARD_EDIT"):
            self.guard()

    def test_source_can_update_previously_bound_bytes(self):
        self.files["README.md"] += b"canonical edit"
        self.guard()

    def test_incomplete_overlay_fails_closed(self):
        self.names.remove("holo/banner.svg")
        with self.assertRaisesRegex(self.error, "PARTIAL_PROVIDER_CARD"):
            self.guard()

    def test_wholesale_removal_from_an_existing_deployment_fails_closed(self):
        self.names.difference_update(EXACT)
        with self.assertRaisesRegex(self.error, "PARTIAL_PROVIDER_CARD"):
            self.guard()

    def test_reviewed_governance_stamp_matches_immutable_provider_bytes(self):
        # HF 7434786ee379988873b980cba795d30a838b3bdf: the only
        # manifest mismatch was README, with a governance footer and CRLF.
        # Adopt exact bytes in source; do not special-case the writer guard.
        self.assertEqual(
            hashlib.sha256(self.files["README.md"]).hexdigest(),
            "d648724770e7fe4aaf0bccf779b7aa903022acd7c45bdb4a5ff00fa7f0f374b6",
        )
        self.assertEqual(len(self.files["README.md"]), 3578)

    def test_governance_stamp_reconciliation_preserves_drift_rejection(self):
        footer = b"\n---\nGovernance: SZLHOLDINGS estate asset, provenance-governed (measured truth doctrine).\n"
        source = self.files["README.md"].replace(b"\r\n", b"\n")
        prior = source.removesuffix(footer)
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
                         "b5bd63ea6d93defebb32a319e333474a99209fac44ce62183e073f6df2d62f70")
        stamped = (prior + footer).replace(b"\n", b"\r\n")
        self.assertEqual(hashlib.sha256(stamped).hexdigest(),
                         "d648724770e7fe4aaf0bccf779b7aa903022acd7c45bdb4a5ff00fa7f0f374b6")
        deployment = json.loads(self.provider["deployment.json"])
        row = next(row for row in deployment["files"] if row["path"] == "README.md")
        row.update(bytes=len(prior), sha256=hashlib.sha256(prior).hexdigest())
        self.provider["deployment.json"] = json.dumps(deployment).encode()
        self.provider["README.md"] = stamped
        publisher["guard_card_readback"](self.names,
            "7434786ee379988873b980cba795d30a838b3bdf", self.files,
            lambda name, rev: self.provider[name])
        self.provider["README.md"] += b"another unreviewed edit"
        with self.assertRaisesRegex(self.error, "UNBOUND_PROVIDER_CARD_EDIT"):
            self.guard()
