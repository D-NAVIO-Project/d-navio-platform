#!/usr/bin/env python3
"""Look for passwords, keys and tokens in a git repository, history included.

    python3 scripts/ci/check_secrets.py            this branch and its history
    python3 scripts/ci/check_secrets.py --all      every branch
    python3 scripts/ci/check_secrets.py -C DIR     another repository

Needs only Python and git. Every version of every file is read once, so a secret
that was deleted later is still found: it can still be read in the history.

Finding one? Replace the secret with a new one first; removing it from the code
does not make it private again. If it is not a real secret (a test value, an
example), add its fingerprint to .github/allowed-secrets.txt with a reason:

    3f9a1c0b7d2e  example token in the partner guide

Exits 1 if anything is found. Values are never printed in full.
"""
import argparse
import hashlib
import math
import os
import re
import subprocess
import sys

ALLOW_FILE = ".github/allowed-secrets.txt"
MAX_SIZE = 5 * 1024 * 1024

# Secrets that can be recognised by their shape alone.
SHAPES = [
    ("private key", r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----\s*(?:\\n)?[A-Za-z0-9+/=\s\\]{40,}"),
    ("GitHub token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})"),
    ("GitLab token", r"\bglpat-[A-Za-z0-9_-]{20,}"),
    ("AWS key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Google key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("Slack token", r"\bxox[abeprs]-[0-9A-Za-z-]{20,}"),
    ("AI service key", r"\bsk-(?:ant-|proj-|svcacct-)?[A-Za-z0-9_-]{32,}"),
    ("package registry token", r"\b(?:npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{50,})"),
    ("signed token (JWT)", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}"),
]
SHAPES = [(name, re.compile(pattern)) for name, pattern in SHAPES]

# user:password@host in an address.
ADDRESS = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@\"'<>{}$]+:([^\s/@\"'<>{}$]{3,})@[^\s\"']")

# password = "value", CLIENT_SECRET=value, --from-literal=token=value ...
WORDS = r"(?:password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credentials?)"
SETTING = re.compile(
    r"(?i)(?<![\w$])([\w.-]*" + WORDS + r"[\w.-]*)[\"']?\s*(?:=>|:=|[:=])\s*(?:\"([^\"\n]{8,200})\"|'([^'\n]{8,200})'|([^\s\"'`,;#(){}\[\]]{8,200})(?=[\s\"'`,;#]|$))",
    re.M)
# Kubernetes style, on two lines: name: DB_PASSWORD / value: ...
PAIR = re.compile(r"(?i)\bname:\s*[\"']?([\w.-]*" + WORDS + r"[\w.-]*)[\"']?\s*\n\s*value:\s*[\"']?([^\s\"'#]{8,200})")
# Authorization: Bearer ... / Basic ..., and curl -u user:password.
HEADER = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9+/=_.~-]{16,})")
USER = re.compile(r"(?:^|\s)(?:-u|--user)[\s=]*[\"']?[^\s:\"'$<{]+:([^\s\"'$<>{}]{6,200})", re.M)
# Files that hold secrets or people's data by their nature.
FILES = re.compile(r"(?i)(?:^|/)(?:\.env(?!\.(?:example|sample|template)$)(?:\.[\w-]+)?|id_(?:rsa|dsa|ecdsa|ed25519)|kubeconfig(?:\.ya?ml)?|"
                   r"people[\w-]*\.csv|[^/]+\.(?:key|p12|pfx|jks|keystore|ppk|kdbx))$")
# Settings that name, locate or describe a secret rather than hold it.
NOT_A_VALUE = re.compile(r"(?i)(name|names|url|uri|endpoint|path|file|dir|ref|id|type|policy|class|handler|header|alias|scope|length|size|lifespan|expiry|ttl|count|limit|field|format|prefix|label|hash|sha256)$")
PLACEHOLDER = re.compile(r"(?i)^[<$%{\[(*]|\$\{|\$\(|\{\{|<[\w -]+>|\.\.\.|x{4,}|\*{3,}|placeholder|(?<![a-z0-9])example(?![a-z0-9])|change-?me|dummy|replace|your[-_ ]|redacted|os\.environ|getenv|process\.env|secrets\.|local-test|^(?:test|fake|mock)|^pass(?:word)?$")


def entropy(text):
    counts = [text.count(c) for c in set(text)]
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts)


def looks_real(value, of_a_person=False):
    """Tell a password or key from a word, a path or a placeholder."""
    if PLACEHOLDER.search(value) or " " in value.strip():
        return False
    if "://" in value or re.match(r"^[./~]|^[A-Za-z]:\\", value):   # an address or a path
        return False
    if re.match(r"^[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)+(?:\(|$)", value):  # code: a.b.c
        return False
    kinds = sum(bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    # People also choose passwords without a digit: CorrectHorseBattery, blue-Horse!
    if of_a_person and len(value) >= 10 and re.search(r"[a-z]", value) and re.search(r"[A-Z]", value):
        return True
    if not re.search(r"[0-9]", value) or not re.search(r"[A-Za-z]", value):
        return False
    # Words joined by dashes with a short number, e.g. t42-secrets, v1.2-dev.
    if re.match(r"^[a-z]+\d{0,3}(?:[-_./][a-z]+\d{0,3})*$", value) and len(re.findall(r"\d", value)) <= 3:
        return False
    return entropy(value) >= (2.5 if kinds >= 3 else 3.0)


def find(text):
    """Yield (position, what, value) for everything that looks like a secret."""
    taken = []
    for what, pattern in SHAPES:
        for m in pattern.finditer(text):
            taken.append(m.span())
            yield m.start(), what, m.group(0)
    for m in ADDRESS.finditer(text):
        if not PLACEHOLDER.search(m.group(1)):
            taken.append(m.span(1))
            yield m.start(1), "password in an address", m.group(1)
    for m in SETTING.finditer(text):
        group = next(i for i in (2, 3, 4) if m.group(i) is not None)
        value, start = m.group(group), m.start(group)
        if any(a <= start < b or start <= a < m.end(group) for a, b in taken):
            continue
        person = re.search(r"(?i)pass(?:word|wd|phrase)|pwd", m.group(1)) is not None
        if not NOT_A_VALUE.search(m.group(1)) and looks_real(value, person):
            taken.append((start, m.end(group)))
            yield start, "value of '{}'".format(m.group(1)[-40:]), value
    for pattern, group, label in ((PAIR, 2, "value of '{}'"), (HEADER, 2, "'{}' login"), (USER, 1, "password in a command")):
        for m in pattern.finditer(text):
            start, end = m.span(group)
            if any(a <= start < b for a, b in taken):
                continue
            if not (pattern is PAIR and NOT_A_VALUE.search(m.group(1))) and looks_real(m.group(group), pattern is USER):
                taken.append((start, end))
                yield start, label.format(m.group(1)[-40:]), m.group(group)


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def masked(value):
    first = value.split("\n")[0]
    if first.startswith("-----BEGIN"):
        return first[:40]
    if FILES.search(value):
        return value
    return first[:4] + "…" + " ({} characters)".format(len(value))


class Repo:
    def __init__(self, root):
        self.root = root

    def git(self, *args, **kwargs):
        r = subprocess.run(["git", "-C", self.root, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
        if r.returncode:
            sys.exit("git {}: {}".format(args[0], r.stderr.decode("utf-8", "replace").strip()))
        return r.stdout

    def files(self, everything):
        """Yield (blob id, path, content) of every version of every file; no content for a binary one."""
        if self.git("rev-parse", "--is-shallow-repository").strip() == b"true":
            sys.exit("Only part of the history is here. In a pipeline, check out with fetch-depth: 0.")
        revisions = ["--all"] if everything else ["HEAD"]
        paths = {}
        for line in self.git("rev-list", "--objects", *revisions).decode("utf-8", "replace").splitlines():
            sha, _, path = line.partition(" ")
            if path:
                paths.setdefault(sha, path)
        out = self.git("cat-file", "--batch", input="\n".join(paths).encode() + b"\n")
        at = 0
        for sha, path in paths.items():
            end = out.index(b"\n", at)
            _, kind, size = out[at:end].split()
            size, at = int(size), end + 1
            content, at = out[at:at + size], at + size + 1
            if kind == b"blob":
                text = size <= MAX_SIZE and b"\0" not in content[:8000]
                yield sha, path, content.decode("utf-8", "replace") if text else ""

    def commit_of(self, sha):
        return self.git("log", "--all", "--format=%h %cs", "--diff-filter=AM", "--find-object=" + sha).decode().split("\n")[-2:][0]


def allowed(root):
    entries, problems = set(), []
    path = os.path.join(root, ALLOW_FILE)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for number, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                mark, _, reason = line.partition(" ")
                if not re.match(r"^[0-9a-f]{12}$", mark) or not reason.strip():
                    problems.append("{}:{}: needs a fingerprint and a reason".format(ALLOW_FILE, number))
                entries.add(mark)
    if problems:
        sys.exit("\n".join(problems))
    return entries


def scan(root, everything=False):
    """Return one entry per different secret: where it is, and whether it is still in the code."""
    repo, allow, found = Repo(root), allowed(root), {}
    listing = repo.git("ls-tree", "-r", "HEAD").decode("utf-8", "replace").splitlines()
    current = {}
    for line in listing:
        meta, _, path = line.partition("\t")
        current.setdefault(meta.split()[2], path)
    count = 0
    for sha, path, text in repo.files(everything):
        count += 1
        findings = list(find(text))
        if FILES.search(path):
            findings.append((0, "file that should not be in a repository", path))
        for position, what, value in findings:
            mark = fingerprint(value)
            if mark in allow:
                continue
            entry = found.setdefault(mark, {"what": what, "value": masked(value), "places": []})
            entry["places"].append((sha in current, current.get(sha, path), text.count("\n", 0, position) + 1, sha))
    return repo, found, count


def main():
    parser = argparse.ArgumentParser(description="Look for passwords, keys and tokens in a git repository.")
    parser.add_argument("-C", dest="root", default=".", help="the repository (default: this folder)")
    parser.add_argument("--all", action="store_true", help="every branch, not only this one")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    repo, found, count = scan(args.root, args.all)
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for mark, entry in sorted(found.items(), key=lambda e: not any(p[0] for p in e[1]["places"])):
        places = sorted(entry["places"], reverse=True)
        now, path, line, sha = places[0]
        where = "{}:{}".format(path, line)
        if not now:
            where += "  (only in the history, commit {})".format(repo.commit_of(sha))
        text = "{}: {}  fingerprint {}".format(entry["what"], entry["value"], mark)
        print("{}\n    {}".format(where, text))
        if len({p[1] for p in places}) > 1:
            print("    also in: " + ", ".join(sorted({p[1] for p in places} - {path})[:5]))
        if in_actions and now:
            print("::error file={},line={}::Possible secret: {}".format(path, line, text))
    if found:
        print("\n{} possible secret(s) in {} file versions.\n"
              "Real one: replace it with a new secret first, then remove it from the code.\n"
              "Not a secret: add its fingerprint and a reason to {}.".format(len(found), count, ALLOW_FILE))
        return 1
    print("No secrets found in {} file versions.".format(count))
    return 0


if __name__ == "__main__":
    sys.exit(main())
