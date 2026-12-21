#!/usr/bin/env python3
"""Check GitHub Actions workflows for unsafe settings.

    python3 scripts/ci/check_workflows.py            this repository
    python3 scripts/ci/check_workflows.py -C DIR     another repository

Our pipelines can reach the platform VM, so a mistake in one of them can matter
more than a mistake in the code. Exits 1 if it finds:

  outside code      an action from another organisation that is not fixed to one
                    commit: whoever controls it could change what our pipeline
                    runs. Actions by GitHub itself are accepted.
  outside download  a program fetched and used without comparing its checksum, or a
                    package installed without saying which version
  injected text     text that anyone can write (a pull request title, a branch
                    name, an input) placed directly in a command
  VM exposed        a job on our own machine that a pull request can start
  loose trigger     pull_request_target, or a follow-up workflow that does not
                    make sure it follows a push
  no permissions    the default access rights of the pipeline's token, or all of them
"""
import argparse
import os
import pathlib
import re
import sys

import yaml

GITHUB = {"actions", "github"}
OURS = "d-navio-project"
# Written by whoever opens an issue or pull request, or pushes a branch.
ANYONE = re.compile(r"\$\{\{[^}]*\b(github\.head_ref|github\.ref_name|github\.event\.(?:issue|pull_request|comment|review|discussion|head_commit|commits|workflow_run\.head_)[^}]*|inputs\.[\w-]+|github\.event\.inputs\.[\w-]+)[^}]*\}\}")
DOWNLOAD = re.compile(r"\b(?:curl|wget)\b[^\n]*(?:\\\n[^\n]*)*")
PACKAGE = re.compile(r"\b(?:pip3?\s+install|pipx\s+(?:run|install)|npx|npm\s+(?:install|i)\s+(?:-g|--global))\s+(?:(?!-r\b|-e\b|--req|--edit)-{1,2}[\w-]+\s+)*([@\w][\w./@=<>~-]*)")
USED = re.compile(r"\|\s*(?:sudo\s+)?(?:tar|sh|bash|python3?|gunzip|install)\b|releases/|\.(?:tar\.gz|tgz|zip|deb|sh)\b")


def steps_of(job):
    return [s for s in job.get("steps") or [] if isinstance(s, dict)]


def check(path, text):
    """Return (line number, problem) for every problem in one workflow."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        return [(getattr(getattr(error, "problem_mark", None), "line", 0) + 1, "not valid YAML")]
    if not isinstance(data, dict):
        return []
    lines = text.split("\n")
    problems = []

    def line_of(needle):
        return next((n for n, l in enumerate(lines, 1) if needle in l and not l.lstrip().startswith("#")), 1)

    def report(needle, message):
        problems.append((line_of(needle), message))

    on = data.get("on", data.get(True))  # YAML reads a bare "on" as true
    triggers = {on} if isinstance(on, str) else set(on or ())
    jobs = {k: v for k, v in (data.get("jobs") or {}).items() if isinstance(v, dict)}

    for name, job in jobs.items():
        for use in [job.get("uses")] + [s.get("uses") for s in steps_of(job)]:
            if not use or use.startswith("./"):
                continue
            owner = use.split("/")[0].lower()
            version = use.partition("@")[2]
            if use.startswith("docker://"):
                if "@sha256:" not in use:
                    report(use, "outside code: '{}' is not fixed to a digest".format(use))
            elif owner not in GITHUB | {OURS} and not re.match(r"^[0-9a-f]{40}$", version):
                report(use, "outside code: '{}' can be changed by its owner. Use our own script or a tool that is "
                            "already on GitHub's machines, or fix it to a full commit id".format(use))
        for step in steps_of(job):
            run = step.get("run")
            if str(step.get("uses", "")).startswith("actions/github-script@"):
                run = (step.get("with") or {}).get("script")  # also a command
            if not isinstance(run, str):
                continue
            for m in PACKAGE.finditer(run):
                name = m.group(1)
                if "==" not in name and "@" not in name[1:]:
                    report(m.group(0), "outside download: say which version of '{}' to install".format(name))
            for m in ANYONE.finditer(run):
                report(m.group(0), "injected text: '{}' is placed directly in a command. Pass it through "
                                   "'env' and use the variable".format(m.group(1)))
            for m in DOWNLOAD.finditer(run):
                if USED.search(m.group(0)) and not re.search(r"sha(?:256|512)sum", run):
                    report(m.group(0).split("\n")[0].strip()[:40],
                           "outside download: compare the file with a known checksum before using it")
        runner = job.get("runs-on")
        if "self-hosted" in (runner if isinstance(runner, list) else [runner]) and triggers & {"pull_request", "pull_request_target"}:
            report("self-hosted", "VM exposed: job '{}' runs on our own machine and a pull request can start it".format(name))
    open_jobs = [n for n, j in jobs.items() if "permissions" not in j]
    if "permissions" not in data and open_jobs:
        report("jobs:", "no permissions: {} job(s) get the default access rights. Add this at the top of the file: "
                        "permissions: {{ contents: read }}".format(len(open_jobs)))
    if "write-all" in [data.get("permissions")] + [j.get("permissions") for j in jobs.values()]:
        report("write-all", "no permissions: write-all gives the pipeline every right. List only what it needs")
    if "pull_request_target" in triggers:
        report("pull_request_target", "loose trigger: pull_request_target gives strangers' pull requests our secrets")
    if "workflow_run" in triggers and not re.search(r"workflow_run\.event\s*==\s*'push'", text):
        report("workflow_run", "loose trigger: make sure it follows a push: github.event.workflow_run.event == 'push'")
    return sorted(set(problems))


def main():
    parser = argparse.ArgumentParser(description="Check GitHub Actions workflows for unsafe settings.")
    parser.add_argument("-C", dest="root", default=".", help="the repository (default: this folder)")
    root = pathlib.Path(parser.parse_args().root)
    files = sorted(p for p in (root / ".github").rglob("*") if p.suffix in (".yml", ".yaml") and p.name != "dependabot.yml")
    count = 0
    for path in files:
        name = path.relative_to(root).as_posix()
        for line, problem in check(name, path.read_text(encoding="utf-8")):
            count += 1
            print("{}:{}\n    {}".format(name, line, problem))
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print("::error file={},line={}::{}".format(name, line, problem))
    print("\n{} problem(s) in {} workflow file(s).".format(count, len(files)) if count
          else "No problems in {} workflow file(s).".format(len(files)))
    return 1 if count else 0


if __name__ == "__main__":
    sys.exit(main())
