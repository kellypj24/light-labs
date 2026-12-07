import subprocess
import tempfile
import unittest
from pathlib import Path

from light_labs.agents.roll import evidence

PYPROJECT = """[project]
name = "t"
requires-python = ">=3.11"
dependencies = ["boto3>=1.40", "pyyaml>=6"]

[dependency-groups]
dev = ["ruff>=0.16", "pytest>=9"]
"""
CI = "name: CI\non: pull_request\njobs:\n  t:\n    steps:\n      - uses: astral-sh/setup-uv@v7\n"
WEEKLY = (
    "name: Weekly\non:\n  schedule:\n    - cron: '0 6 * * 1'\njobs:\n  t:\n    steps:\n"
    "      - uses: astral-sh/setup-uv@v7\n      - uses: peter-evans/create-pull-request@v7\n"
)
FILES = {
    "svc/pyproject.toml": PYPROJECT,
    "svc/.python-version": "3.13\n",
    "svc/uv.lock": 'name = "boto3"\nname = "urllib3"\nname = "ruff"\n',
    "svc/src/store.py": "import os\nimport boto3\nfrom yaml import safe_load\n",
    "svc/tests/test_store.py": "from boto3.session import Session\n",
    "svc/justfile": "lint:\n    ruff check .\n",
    "other/app.py": "import boto3\n",
    ".github/workflows/ci.yml": CI,
    ".github/workflows/weekly.yml": WEEKLY,
    "infra/main.tf": 'source = "snowflakedb/snowflake"\n',
    "infra/.terraform.lock.hcl": 'provider "registry.terraform.io/snowflakedb/snowflake" {}\n',
}


IMPORTED = (
    "2 Python file(s) import `boto3` (1 of them tests): svc/src/store.py, svc/tests/test_store.py."
)
NOT_RUN = (
    "Workflows that use `astral-sh/setup-uv` and did NOT run on this PR, so CI never ran the "
    "new version there: weekly.yml."
)


class EvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        for name, text in FILES.items():
            path = cls.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git = ["git", "-C", str(cls.root), "-c", "user.name=t", "-c", "user.email=t@t"]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(git + args, check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def gather(self, package, files, directory="/svc", jobs=None, body=None):
        f = {"package": package, "files": files, "directory": directory, "jobs": jobs or {}}
        return evidence.gather(self.root, f, body)

    def test_an_imported_runtime_package(self):
        self.assertEqual(self.gather("boto3", ["svc/uv.lock"]), [
            "This project: requires-python >=3.11, runs on Python 3.13.",
            "boto3 is declared in pyproject.toml under dependencies.",
            IMPORTED,
        ])  # fmt: skip

    def test_a_dev_tool_nothing_imports_and_a_renamed_import(self):
        lines = self.gather("ruff", ["svc/uv.lock"])
        self.assertIn("ruff is declared in pyproject.toml under dependency-groups.dev.", lines)
        self.assertIn("No Python file imports `ruff`. Named in: svc/justfile.", lines)
        self.assertIn("1 Python file(s) import `yaml`", self.gather("pyyaml", ["svc/uv.lock"])[2])

    def test_a_package_only_the_lock_file_names(self):
        lines = self.gather("urllib3", ["svc/uv.lock"])
        self.assertIn("lock file only", lines[1])
        self.assertEqual(lines[2], "No Python file imports `urllib3`.")

    def test_an_action_says_which_of_its_workflows_ran(self):
        ran = {"workflows": ["CI"], "passed": ["t"], "skipped": ["u"]}
        files = [".github/workflows/ci.yml", ".github/workflows/weekly.yml"]
        self.assertEqual(self.gather("astral-sh/setup-uv", files, "/", ran), [
            "CI jobs that ran and passed: t.",
            "CI jobs skipped: u.",
            "Workflows that use `astral-sh/setup-uv` and ran on this PR: ci.yml.",
            NOT_RUN,
        ])  # fmt: skip
        only = self.gather("peter-evans/create-pull-request", files[1:], "/", ran)
        self.assertIn("did NOT run on this PR", only[-1])
        self.assertEqual(len(only), 3)

    def test_findings_name_the_workflows_that_did_not_run(self):
        f = {"package": "astral-sh/setup-uv", "files": [".github/workflows/ci.yml"],
             "directory": "/", "jobs": {"workflows": ["CI"]}}  # fmt: skip
        self.assertEqual(evidence.findings(self.root, f)["unrun"], ["weekly.yml"])
        f["jobs"] = {"workflows": ["CI", "Weekly"]}
        self.assertEqual(evidence.findings(self.root, f)["unrun"], [])
        self.assertIsNone(evidence.findings("/no/such/repo", f)["unrun"])
        self.assertEqual(evidence.kind(["infra/.terraform.lock.hcl"]), "terraform")
        self.assertEqual(evidence.kind(["svc/uv.lock"]), "python")

    def test_a_terraform_provider(self):
        lines = self.gather("snowflakedb/snowflake", ["infra/.terraform.lock.hcl"], "/infra")
        self.assertEqual(
            lines,
            ["Terraform provider `snowflakedb/snowflake`, named in 1 .tf file(s) under infra."],
        )

    def test_a_group_is_read_from_the_body(self):
        body = "| [boto3](https://x) | `1.0.0` | `1.0.1` |\n| [ruff](https://y) | `0.1.0` | `0.2.0` |\n"
        self.assertEqual(
            evidence.group(body), [("boto3", "1.0.0", "1.0.1"), ("ruff", "0.1.0", "0.2.0")]
        )
        lines = self.gather(None, ["svc/uv.lock"], body=body)
        self.assertEqual(sum("is declared" in line for line in lines), 2)
        self.assertEqual(evidence.group("Updates `a` from 1.0 to 1.1\n"), [("a", "1.0", "1.1")])

    def test_no_checkout_gives_only_what_the_pr_says(self):
        f = {"package": "boto3", "files": ["uv.lock"], "directory": "/", "jobs": {"passed": ["t"]}}
        self.assertEqual(evidence.gather("/no/such/repo", f), ["CI jobs that ran and passed: t."])
        with tempfile.TemporaryDirectory() as plain:  # a folder that is not a checkout
            self.assertEqual(evidence.gather(plain, f), ["CI jobs that ran and passed: t."])

    def test_module_names(self):
        self.assertEqual(evidence.module("dagster-dbt"), "dagster_dbt")
        self.assertEqual(
            evidence.module("apache-airflow-providers-amazon"), "airflow.providers.amazon"
        )
        self.assertEqual(evidence.module("moto[s3,server]"), "moto")


if __name__ == "__main__":
    unittest.main()
