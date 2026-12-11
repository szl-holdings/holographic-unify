"""Exact source presentation assets and preserved Space card boundaries."""
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "space"
EXPECTED = {
    "szl-tokens.css": "94925165c9c80831cc67d6ea405ea468ab2aff57ef8474863b7431ca8391a57a",
    "szl-source.json": "b243c96a93ab5b78e8093ae08e098ce051c8f61b6e45b90a9ebdce32fba36924",
    "szl-icon-32.svg": "6e2b7d72a3af3d9602b79de41df0194ede6496a9661f057108ec224c0efc92e6",
    "favicon.svg": "6e2dc7c9794dc452fbccb44ffadbd168c2584361904e8bcaeba542427d9e1a3a",
    "apple-touch-icon.png": "ddeb873e960f14c41078d82cad4f7bb5a40dca555867ac3c3fb869ce46bbef6c",
    "szl-holo-v2.css": "742352cb9e4cd3c4cb2eb4c5d29d27fd2794dcff9e99d53f05e9533e90934d2b",
    "szl-holo-v2.js": "23f58be56300d7024f53c80ac8133df9ec05d258e3ca9e4ff6bba5ac6e13232f",
}


class EntryDocument(HTMLParser):
    """Read actual resource elements; comments do not establish a binding."""

    def __init__(self, text):
        super().__init__()
        self.resources = []
        self.scripts = []
        self.styles = 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.scripts.append(attrs)
            self.resources.append((tag, attrs.get("src")))
        elif tag == "img":
            self.resources.append((tag, attrs.get("src")))
        elif tag == "link":
            self.resources.append((attrs.get("rel"), attrs.get("href")))
        elif tag == "style":
            self.styles += 1


class NativeFrontendTests(unittest.TestCase):
    def test_entrypoint_loads_only_the_native_local_resource_map(self):
        document = EntryDocument((SPACE / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(document.resources, [
            ("icon", "./favicon.svg"),
            ("apple-touch-icon", "./apple-touch-icon.png"),
            ("stylesheet", "./szl-tokens.css"),
            ("stylesheet", "./unify.css"),
            ("script", "./unify.js"),
            ("stylesheet", "./szl-holo-v2.css"),
            ("img", "./szl-icon-32.svg"),
            ("script", "./szl-holo-v2.js"),
        ])
        self.assertEqual(len(document.scripts), 2)
        self.assertIn("defer", document.scripts[0])
        self.assertIn("defer", document.scripts[1])
        self.assertEqual(document.styles, 0)
        for _, resource in document.resources:
            with self.subTest(resource=resource):
                self.assertTrue((SPACE / resource).is_file())
                self.assertFalse((SPACE / resource).is_symlink())

    def test_resource_parser_does_not_accept_commented_or_inline_bindings(self):
        self.assertEqual(EntryDocument('<!-- <script src="./unify.js"></script> -->').resources, [])
        self.assertEqual(EntryDocument('<script>/* ./unify.js */</script>').resources, [("script", None)])

    def test_native_projection_is_exact_and_distinguishes_the_installed_subset(self):
        projection = json.loads((SPACE / "szl-projection.json").read_bytes())
        self.assertEqual(projection["repository"], "https://github.com/szl-holdings/szl-brand")
        self.assertEqual(projection["bundle_revision"], "218476fd5eb54393eefbc153e5223c0f73194495")
        self.assertEqual(projection["qualified_token_source_revision"], "90b1048c920ee54c35aa85cce96f9f4e06e85839")
        self.assertEqual(sorted(a["installed_path"] for a in projection["assets"]), sorted(EXPECTED))
        self.assertIn("Unsigned projection metadata", projection["qualification"])
        for name, expected in EXPECTED.items():
            with self.subTest(name=name):
                body = (SPACE / name).read_bytes()
                row = next(a for a in projection["assets"] if a["installed_path"] == name)
                self.assertEqual(hashlib.sha256(body).hexdigest(), expected)
                self.assertEqual(row["sha256"], expected)
                self.assertEqual(row["bytes"], len(body))
                self.assertRegex(row["source_revision"], r"^[0-9a-f]{40}$")

    def test_honesty_declarations_and_native_identity_are_source_visible_without_javascript(self):
        html = (SPACE / "index.html").read_text()
        for phrase in ["ROADMAP", "UNAVAILABLE", "Conjecture 1", "UNSIGNED-honest", "BLUEPRINT_NOT_TRAINED", "K3 dump REFUSED", "proven_trust: false", "21 tokens / 2053 ms"]:
            self.assertIn(phrase, html)
        self.assertLess(html.index('href="./szl-tokens.css"'), html.index('href="./unify.css"'))
        self.assertIn('src="./szl-icon-32.svg" width="40" height="40"', html)
        self.assertIn('href="./api/build-info"', html)
        self.assertIn('width=device-width,initial-scale=1,viewport-fit=cover', html)
        self.assertNotRegex(html, r'<(?:svg|canvas)\b')
        self.assertNotIn('src="./szl-space-hologram.js"', html)
        self.assertRegex(html, r'id="appearance"[^>]+hidden')
        self.assertRegex(html, r'id="refresh-identity"[^>]+hidden')
        script = (SPACE / "unify.js").read_text()
        self.assertEqual(len(re.findall(r'\bfetch\(', script)), 1)
        self.assertIn('credentials: "omit"', script)
        self.assertIn('/^0{40}$/.test(sha)', script)
        self.assertIn('redirect: "error"', script)
        self.assertNotRegex(script, r'\b(?:innerHTML|localStorage|sessionStorage|setInterval)\b')
        css = (SPACE / "unify.css").read_text()
        for required in ["100dvh", "safe-area-inset-top", "safe-area-inset-right", "safe-area-inset-bottom", "safe-area-inset-left", "prefers-reduced-motion", "prefers-contrast", "forced-colors", "@media print"]:
            self.assertIn(required, css)
        self.assertNotRegex(css, r'@import\b|https?://|overflow-x:\s*(?:hidden|clip)')

    def test_browser_stage_handles_nested_source_owned_card_assets(self):
        # This is also exercised by the existing browser workflow's
        # test_native_frontend.py selector, so it cannot silently fall out
        # of required CI after the standalone stage regression is added.
        from test_qualify_native_stage import stage_fixture

        exit_code, started, content_exact = stage_fixture(nested=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(started, "RUN")
        self.assertTrue(content_exact)

    def test_browser_stage_preserves_flat_file_boot(self):
        from test_qualify_native_stage import stage_fixture

        exit_code, started, content_exact = stage_fixture(nested=False)
        self.assertEqual(exit_code, 0)
        self.assertEqual(started, "RUN")
        self.assertTrue(content_exact)

    def test_presentation_evidence_upload_fails_closed_when_missing(self):
        workflow = (ROOT / ".github/workflows/szl-holographic-space-v2.yml").read_text(encoding="utf-8")
        self.assertIn("if-no-files-found: error", workflow)
        self.assertNotIn("if-no-files-found: warn", workflow)


if __name__ == "__main__":
    unittest.main()
