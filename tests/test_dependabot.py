import io
import tempfile
import unittest
from pathlib import Path

from light_labs import dependabot

GROUPED = """version: 2
updates:
  - package-ecosystem: uv
    directories: [/a, /b]
    schedule: {interval: weekly}
    groups:
      python: {group-by: dependency-name}
  - package-ecosystem: github-actions
    directory: /
    schedule: {interval: weekly}
    groups:
      actions: {patterns: ["*"], update-types: [minor, patch]}
"""


class DependabotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def repo(self, config=GROUPED):
        for name in ("a/uv.lock", "b/uv.lock", ".github/workflows/ci.yml"):
            self.write(name)
        if config is not None:
            self.write(dependabot.CONFIG, config)

    def test_nothing_to_update_is_skipped(self):
        self.write("README.md")
        self.assertIsNone(dependabot.audit(self.root))

    def test_grouped_and_covered_passes(self):
        self.repo()
        self.assertEqual(dependabot.audit(self.root), {"entries": 2, "errors": []})

    def test_missing_config(self):
        self.repo(config=None)
        self.assertEqual(
            dependabot.audit(self.root)["errors"], ["no .github/dependabot.yml (3 manifest(s))"]
        )

    def test_uncovered_manifest(self):
        self.repo()
        self.write("c/uv.lock")
        self.write("web/package.json")
        self.assertEqual(
            dependabot.audit(self.root)["errors"], ["/web: no `npm` entry", "/c: no `uv` entry"]
        )

    def test_entry_without_groups(self):
        self.repo(GROUPED.replace("    groups:\n      python: {group-by: dependency-name}\n", ""))
        self.assertEqual(
            dependabot.audit(self.root)["errors"], ["/a, /b: `uv` entry has no groups"]
        )

    def test_root_manifest_and_glob_directories(self):
        self.write("uv.lock")
        self.write("tools/x/uv.lock")
        self.write(
            dependabot.CONFIG,
            "updates:\n"
            "  - package-ecosystem: uv\n    directory: /\n    groups: {g: {patterns: ['*']}}\n"
            "  - package-ecosystem: uv\n    directories: ['/tools/*']\n"
            "    groups: {g: {patterns: ['*']}}\n",
        )
        self.assertEqual(dependabot.audit(self.root)["errors"], [])

    def test_archive_is_skipped(self):
        self.write("archive/old/uv.lock")
        self.assertIsNone(dependabot.audit(self.root))

    def test_report(self):
        out = io.StringIO()
        dependabot.report(self.root, {"entries": 1, "errors": ["/c: no `uv` entry"]}, out)
        self.assertEqual(out.getvalue(), f"{self.root.name}: 1 entry\n  error: /c: no `uv` entry\n")


if __name__ == "__main__":
    unittest.main()
