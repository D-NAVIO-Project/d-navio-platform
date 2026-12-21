"""Tests for check_secrets.py and check_workflows.py.

    python3 -m unittest discover -s scripts/ci -p 'test_*.py'

The planted secrets are put together while the tests run, so that this file does not
contain anything that looks like one.
"""
import contextlib
import hashlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_secrets  # noqa: E402
import check_workflows  # noqa: E402

RANDOM = hashlib.sha256(b"d-navio").hexdigest()
LETTERS = "aB3dE5gH7jK9mN2pQ4sT6vW8xY0zC1fG3hJ5"
SECRETS = {
    "GitHub token": "gh" + "p_" + LETTERS,
    "GitLab token": "glp" + "at-" + LETTERS[:20],
    "AWS key": "AK" + "IA" + "ABCDEFGH23456789",
    "Google key": "AI" + "za" + LETTERS[:35],
    "Slack token": "xo" + "xb-" + RANDOM[:30],
    "AI service key": "s" + "k-ant-" + LETTERS,
    "signed token (JWT)": "ey" + "J" + LETTERS[:20] + ".ey" + "J" + LETTERS[:24] + "." + LETTERS,
    "private key": "-----BEGIN RSA " + "PRIVATE KEY-----\n" + "MIIE" + LETTERS * 3 + "\n",
}


def found(text):
    return [what for _, what, _ in check_secrets.find(text)]


class Shapes(unittest.TestCase):
    def test_known_kinds_are_found(self):
        for what, value in SECRETS.items():
            with self.subTest(what):
                self.assertIn(what, found("some text " + value + " more text"))

    def test_settings_with_a_real_value(self):
        for line in ("password: " + RANDOM[:20], 'client_secret = "' + LETTERS + '"', "KEYCLOAK_ADMIN_PASSWORD=" + LETTERS[:16],
                     '"apiKey": "' + RANDOM + '"', "--from-literal=client-secret=" + LETTERS, "POSTGRES_PASSWORD: Summer" + "2026!",
                     "postgres://user:" + "hunter2" + "@db:5432/x",
                     "curl -d client_secret=" + LETTERS + " https://x", "- name: DB_PASSWORD\n  value: " + LETTERS,
                     "Authorization: Bearer " + LETTERS, "curl -u admin:" + LETTERS[:14] + " https://x",
                     "password: Correct" + "HorseBattery", "password: example" + LETTERS[:12]):
            with self.subTest(line.split(RANDOM[:8])[0][:30]):
                self.assertEqual(len(found(line)), 1)

    def test_placeholders_and_references_are_not(self):
        for line in ("password: <your password>", "client_secret: ${{ secrets.CLIENT_SECRET }}", "PASSWORD=$PASSWORD", 'secret: ""',
                     "adminPassword: placeholder", "secretName: dnavio-tls", "credentials/svc-dml-client-secret",
                     "DNAVIO_KAFKA_CLIENT_SECRET: credentials/svc-dml-client-secret", "KAFKA_TOKEN_URL: https://platform.d-navio.eu/token",
                     'password = os.environ["PASSWORD"]', "token = response.json()", "passwordPolicy: length(12) and notUsername",
                     "Authorization: Bearer <token>", "curl -u admin:$PASSWORD https://x", "- name: DB_PASSWORD\n  value: <password>",
                     "- name: TOKEN_URL\n  value: http://keycloak:8080/token", "Basic authentication-is-not-used-here", "secret: t42-secrets", "https://user:<password>@host/", "postgres://user:${PASSWORD}@db/x", "token: string"):
            with self.subTest(line):
                self.assertEqual(found(line), [])


class History(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.git("init", "-q")
        self.secret = SECRETS["GitHub token"]

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *args],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def commit(self, **files):
        for name, content in files.items():
            (self.root / name).write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_check(self, *flags, root=None):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["check_secrets.py", "-C", str(root or self.root), *flags]), contextlib.redirect_stdout(out), \
                mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            code = check_secrets.main()
        return code, out.getvalue()

    def test_clean_repository_passes(self):
        self.commit(a="hello\n")
        self.assertEqual(self.run_check()[0], 0)

    def test_secret_is_reported_but_never_printed(self):
        self.commit(a="first line\nkey " + self.secret + "\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("a:2", out)
        self.assertIn("::error file=a,line=2::", out)
        self.assertNotIn(self.secret[:12], out)

    def test_files_that_should_not_be_there(self):
        self.commit(**{"people.csv": "email\n", ".env": "A=1\n", ".env.example": "A=1\n", "notes.csv": "a\n"})
        (self.root / "server.key").write_bytes(b"\0binary")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        out = self.run_check()[1]
        for name, expected in (("people.csv", True), (".env", True), ("server.key", True), (".env.example", False), ("notes.csv", False)):
            self.assertEqual(name + ":1\n" in out, expected, name)

    def test_deleted_secret_is_still_found(self):
        self.commit(a="key " + self.secret + "\n")
        self.commit(a="nothing here\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("only in the history", out)

    def test_secret_on_another_branch_needs_all(self):
        self.commit(a="hello\n")
        self.git("checkout", "-qb", "other")
        self.commit(b=self.secret)
        self.git("checkout", "-q", "-")
        self.assertEqual(self.run_check()[0], 0)
        self.assertEqual(self.run_check("--all")[0], 1)

    def test_allowed_with_a_reason_only(self):
        mark = check_secrets.fingerprint(self.secret)
        (self.root / ".github").mkdir()
        self.commit(**{"a": self.secret, ".github/allowed-secrets.txt": mark + "  example in a test\n"})
        self.assertEqual(self.run_check()[0], 0)
        self.commit(**{".github/allowed-secrets.txt": mark + "\n"})
        with self.assertRaises(SystemExit) as stop:
            self.run_check()
        self.assertIn("reason", str(stop.exception))

    def test_partial_history_is_refused(self):
        self.commit(a="1\n")
        self.commit(a="2\n")
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "clone", "-q", "--depth", "1", self.root.as_uri(), folder + "/c"], check=True, stderr=subprocess.DEVNULL)
            with self.assertRaises(SystemExit) as stop:
                self.run_check(root=folder + "/c")
        self.assertIn("fetch-depth: 0", str(stop.exception))


SAFE = """
on: {push: {branches: [main]}}
permissions: {contents: read}
jobs:
  a:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: D-NAVIO-Project/d-navio-platform/.github/workflows/build-component.yml@main
      - env: {TITLE: "${{ github.event.pull_request.title }}"}
        run: echo "$TITLE"
"""


class Workflows(unittest.TestCase):
    def problems(self, text):
        return [p.split(":")[0] for _, p in check_workflows.check("w.yml", text)]

    def test_safe_workflow_passes(self):
        self.assertEqual(self.problems(SAFE), [])

    def test_each_problem(self):
        one_commit = "0123456789abcdef0123456789abcdef01234567"
        cases = {
            "outside code": SAFE.replace("actions/checkout@v4", "someone/action@v1"),
            "injected text": SAFE.replace('echo "$TITLE"', 'echo "${{ github.event.pull_request.title }}"'),
            "outside download": SAFE.replace('echo "$TITLE"', "curl -sL https://example.org/tool.tar.gz | tar -xz"),
            "VM exposed": SAFE.replace("{push: {branches: [main]}}", "[push, pull_request]").replace("ubuntu-24.04", "[self-hosted, dnavio-vm]"),
            "loose trigger": SAFE.replace("{push: {branches: [main]}}", "pull_request_target"),
            "no permissions": SAFE.replace("permissions: {contents: read}", ""),
            "no permissions ": SAFE.replace("{contents: read}", "write-all"),
            "injected text ": SAFE.replace("- uses: actions/checkout@v4", "- {uses: actions/github-script@v7, with: {script: \"log('${{ github.event.issue.title }}')\"}}"),
            "outside download ": SAFE.replace('echo "$TITLE"', "pip install --quiet pyyaml"),
            "outside download  ": SAFE.replace('echo "$TITLE"', "npx some-tool"),
        }
        for kind, text in cases.items():
            with self.subTest(kind):
                self.assertNotEqual(text, SAFE)
                self.assertEqual(self.problems(text), [kind.strip()])
        self.assertEqual(self.problems(SAFE.replace("actions/checkout@v4", "someone/action@" + one_commit)), [])
        for command in ("pip install pyyaml==6.0.3", "pip install -r requirements.txt", "npm ci", "npx tool@1.2.3"):
            self.assertEqual(self.problems(SAFE.replace('echo "$TITLE"', command)), [], command)
        self.assertEqual(self.problems(SAFE.replace("{push: {branches: [main]}}", "{workflow_run: {workflows: [Validate]}}")), ["loose trigger"])


if __name__ == "__main__":
    unittest.main()
