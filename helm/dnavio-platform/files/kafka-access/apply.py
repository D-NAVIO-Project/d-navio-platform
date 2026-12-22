"""Make Kafka's access rules match kafka.access in values.yaml. Runs in the kafka-acls-init Job.

The list is the only source: missing rules are added, and rules that are no longer in
it are removed, also ones made by hand. No component is cut off while this runs, neither
when a topic gets its first rules nor when it loses its last ones.
"""
import json
import re
import subprocess
import sys

TOOL = ["kafka-acls", "--bootstrap-server", "kafka:9092", "--command-config", "/tmp/client.properties"]
EVERYONE = "User:*"
RESOURCE = re.compile(r"ResourcePattern\(resourceType=(\w+), name=(.*?), patternType=(\w+)\)")
ENTRY = re.compile(r"\(principal=(.*?), host=(.*?), operation=(\w+), permissionType=(\w+)\)")


def run(*args):
    result = subprocess.run(TOOL + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if result.returncode or "Error while executing" in result.stdout:
        sys.exit("kafka-acls {}\n{}".format(" ".join(args), result.stdout[-1500:]))
    return result.stdout


def current():
    """Every rule Kafka has: (kind, name, pattern, principal, operation)."""
    rules, resource = set(), None
    for line in run("--list").splitlines():
        found = RESOURCE.search(line)
        if found:
            resource = found.groups()
        found = ENTRY.search(line)
        if found and resource:
            principal, host, operation, permission = found.groups()
            if host != "*" or permission != "ALLOW":
                sys.exit("There is a rule of a kind this job does not manage; remove it by hand: " + line.strip())
            rules.add(resource + (principal, operation))
    return rules


def wanted(access):
    """The rules the list asks for. A name that ends in * stands for all names that start with it."""
    rules = set()

    def add(kind, name, client, *operations):
        pattern = "PREFIXED" if name.endswith("*") and name != "*" else "LITERAL"
        name = name[:-1] if pattern == "PREFIXED" else name
        for operation in operations:
            rules.add((kind, name, pattern, "User:" + client, operation))

    for entry in access["components"]:
        for name in entry.get("publish") or []:
            add("TOPIC", name, entry["client"], "WRITE")
        for name in entry.get("read") or []:
            add("TOPIC", name, entry["client"], "READ")
        for name in entry.get("manage") or []:
            add("TOPIC", name, entry["client"], "ALL")
        for name in entry.get("groups") or []:
            add("GROUP", name, entry["client"], "READ", "DELETE")
    if access["mode"] == "protected":
        rules = {r for r in rules if r[0] == "TOPIC" and r[1] in access["protected"]}
    return rules


def change(action, rules):
    """Add or remove rules, with as few calls as possible: one per client, kind and pattern."""
    calls = {}
    for kind, name, pattern, principal, operation in sorted(rules):
        calls.setdefault((principal, kind, pattern, name), []).append(operation)
    merged = {}
    for (principal, kind, pattern, name), operations in calls.items():
        merged.setdefault((principal, kind, pattern, tuple(operations)), []).append(name)
    for (principal, kind, pattern, operations), names in merged.items():
        print("  {} {} {} {}: {}".format(action, principal, "/".join(operations), kind.lower(),
                                       ", ".join(n + ("*" if pattern == "PREFIXED" else "") for n in names)))
        args = ["--" + action, "--allow-principal", principal, "--resource-pattern-type", pattern.lower()]
        for operation in operations:
            args += ["--operation", operation.capitalize()]
        for name in names:
            args += ["--" + kind.lower(), name]
        run(*(args + (["--force"] if action == "remove" else [])))


def main():
    with open("/etc/kafka-access/access.json", encoding="utf-8") as f:
        access = json.load(f)
    want, have = wanted(access), current()
    print("Mode '{}': {} rules wanted, {} there now.".format(access["mode"], len(want), len(have)))

    def topics(rules):
        return {r[:3] for r in rules if r[0] == "TOPIC"}

    if access["mode"] != "strict":
        # A topic is open until its first rule, and again after its last one. While that
        # changes, open it to everyone, so that nobody is refused halfway.
        changing = topics(want) ^ topics(have)
        opening = {topic + (EVERYONE, operation) for topic in changing for operation in ("READ", "WRITE")} - want - have
        change("add", opening)
        have |= opening
    change("add", want - have)
    # Where no rules remain, the one for everyone goes last.
    last = {r for r in have - want if r[3] == EVERYONE and r[:3] not in topics(want)}
    change("remove", have - want - last)
    change("remove", last)

    left = current()
    if left != want:
        sys.exit("The rules do not match. Missing: {}  Too many: {}".format(sorted(want - left), sorted(left - want)))
    print("Kafka's access rules match the list.")


if __name__ == "__main__":
    main()
