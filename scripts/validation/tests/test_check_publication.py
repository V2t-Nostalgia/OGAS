# SPDX-FileCopyrightText: 2026 Nostalgia and OGAS contributors
# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location("publication_check_test", Path(__file__).parents[1] / "check_publication.py")
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


class PublicationCheckTests(unittest.TestCase):
    def test_links_are_relative_to_the_document(self):
        self.assertEqual(list(check.relative_links("docs/a.md", "[ok](../README.md#here) [web](https://example.org)")),
                         [("README.md", "../README.md")])

    def test_ignored_local_target_does_not_satisfy_staged_link(self):
        result = check.audit({"docs/a.md": b"[raw](../.runtime-evidence/report.json)"})
        self.assertIn({"file": "docs/a.md", "target": "../.runtime-evidence/report.json",
                       "reason": "not_in_staged_source_tree"}, result["errors"])

    def test_fenced_examples_are_not_links(self):
        text = "```python\nx = '[fake](missing)'\n```\n[real](present)"
        self.assertEqual(list(check.relative_links("a.md", text)), [("present", "present")])

    def test_expected_versions_follow_the_staged_package_version(self):
        files = {"src/iag/__init__.py": b'__version__ = "0.6.0a2"'+b'\n',
                 "pyproject.toml": b'version = {attr = "iag.__version__"}',
                 "CITATION.cff": b"version: 0.6.0-alpha.2", ".zenodo.json": b'{"version": "0.6.0-alpha.1"}'}
        reasons = {(e["file"], e["reason"]) for e in check.audit(files)["errors"]}
        self.assertNotIn(("CITATION.cff", "publication_version_mismatch"), reasons)
        self.assertIn((".zenodo.json", "publication_version_mismatch"), reasons)
        self.assertNotIn(("pyproject.toml", "python_version_not_derived"), reasons)
        self.assertIn(("README.md", "missing_language_pair"), reasons)

    def test_missing_package_version_is_reported(self):
        reasons = {e["reason"] for e in check.audit({})["errors"]}
        self.assertIn("python_version_missing", reasons)

