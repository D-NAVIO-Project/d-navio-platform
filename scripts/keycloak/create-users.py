#!/usr/bin/env python3
"""Create accounts for people in the platform realm, from a CSV file.

Run it on the VM. People use the account to sign in to D-NAVIO's web applications
(single sign-on). It gives no access to Keycloak's admin console or to Kafka. Each new person gets a temporary password,
printed once, and must choose their own at the first login.

    python3 scripts/keycloak/create-users.py dnavio-dev ~/people.csv --dry-run
    python3 scripts/keycloak/create-users.py dnavio-dev ~/people.csv

The file has one line per person. Keep it outside this repository: it holds
personal data.

    email,first_name,last_name,organisation,roles
    jane.doe@example.org,Jane,Doe,mag,analyst

  organisation  alias from keycloak.organizations in values.yaml, e.g. mag
  roles         from keycloak.realmRoles, separated by ";". May be empty.

The whole file is checked before anything is created. Running it again is safe:
someone who already has an account keeps their password and is only added to the
organisation and roles in the file. Nothing is ever removed.
"""
import argparse
import base64
import csv
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

COLUMNS = ["email", "first_name", "last_name", "organisation", "roles"]
REALM = os.environ.get("DNAVIO_REALM", "d-navio")
# No characters that are easily confused when read aloud or copied (0 O 1 l I).
ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def kubectl(namespace, *args):
    result = subprocess.run(["kubectl", "-n", namespace, *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if result.returncode:
        sys.exit("kubectl failed: " + result.stderr.strip())
    return result.stdout.strip()


class Keycloak:
    def __init__(self, namespace):
        # KC_URL: Keycloak as seen from here (default: its in-cluster address).
        self.url = os.environ.get("KC_URL") or "http://{}:8080".format(
            kubectl(namespace, "get", "svc", "keycloak", "-o", "jsonpath={.spec.clusterIP}"))
        data = json.loads(kubectl(namespace, "get", "secret", "keycloak-credentials", "-o", "json"))["data"]
        self.login = {k: base64.b64decode(data[k]).decode() for k in ("admin-username", "admin-password")}
        self.token = None

    def call(self, method, path, body=None, form=None):
        headers, data = {}, None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
        elif body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = urllib.request.Request(self.url + path, data, headers, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode()
        return json.loads(text) if text else None

    def admin(self, method, path, body=None):
        # Admin tokens live for one minute, so take a fresh one for every call.
        self.token = None
        self.token = self.call("POST", "/realms/master/protocol/openid-connect/token", form={
            "grant_type": "password", "client_id": "admin-cli",
            "username": self.login["admin-username"], "password": self.login["admin-password"]})["access_token"]
        return self.call(method, "/admin/realms/" + REALM + path, body)


def explain(error):
    """Keycloak's own message, for an error that is about one person."""
    text = error.read().decode("utf-8", "replace")
    try:
        answer = json.loads(text)
        text = answer.get("errorMessage") or answer.get("error_description") or answer.get("error") or text
    except ValueError:
        pass
    return "{} {}".format(error.code, text).strip()


def read_people(path, organisations, roles):
    """Return the rows of the file; stop with every problem found if there is one."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        if reader.fieldnames != COLUMNS:
            sys.exit("The first line of the file must be: " + ",".join(COLUMNS))
        people, problems, seen = [], [], set()
        for row in reader:
            where = "line {}".format(reader.line_num)
            if None in row or None in row.values():
                problems.append(where + ": must have {} values".format(len(COLUMNS)))
                continue
            row = {k: v.strip() for k, v in row.items()}
            row["email"] = row["email"].lower()
            row["roles"] = [r.strip() for r in row["roles"].split(";") if r.strip()]
            if not re.match(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$", row["email"]):
                problems.append(where + ": '{}' is not an email address".format(row["email"]))
            if row["email"] in seen:
                problems.append(where + ": {} is in the file twice".format(row["email"]))
            seen.add(row["email"])
            if not row["first_name"] or not row["last_name"]:
                problems.append(where + ": first and last name are required")
            if row["organisation"] not in organisations:
                problems.append(where + ": no organisation '{}'. There are: {}".format(
                    row["organisation"], ", ".join(sorted(organisations))))
            for role in row["roles"]:
                if role not in roles:
                    problems.append(where + ": no role '{}'. There are: {}".format(role, ", ".join(sorted(roles))))
            people.append(row)
    if problems:
        sys.exit("Nothing was created. Fix the file first:\n  " + "\n  ".join(problems))
    if not people:
        sys.exit("The file has no people in it.")
    return people


def add_person(kc, person, organisations, roles):
    """Create or complete one account. Returns (what happened, temporary password or None)."""
    query = "/users?exact=true&email=" + urllib.parse.quote(person["email"])
    found = kc.admin("GET", query)
    password = None
    if not found:
        password = "-".join("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(4))
        kc.admin("POST", "/users", {
            "username": person["email"], "email": person["email"],
            "firstName": person["first_name"], "lastName": person["last_name"], "enabled": True,
            "credentials": [{"type": "password", "value": password, "temporary": True}]})
        found = kc.admin("GET", query)
    user = found[0]["id"]
    try:
        org = organisations[person["organisation"]]
        # Keycloak answers 409 if they already belong to it.
        try:
            kc.admin("POST", "/organizations/{}/members".format(org), user)
        except urllib.error.HTTPError as error:
            if error.code != 409:
                raise
        if person["roles"]:
            kc.admin("POST", "/users/{}/role-mappings/realm".format(user), [roles[r] for r in person["roles"]])
    except urllib.error.HTTPError as error:
        # The account exists by now, so its password must still be shown.
        return "INCOMPLETE, run again: " + explain(error), password
    return "created" if password else "already had an account", password


def main():
    parser = argparse.ArgumentParser(description="Create login accounts for people, from a CSV file.",
                                     epilog="See the top of this script for the file format.")
    parser.add_argument("namespace", help="dnavio-dev or dnavio-pilot")
    parser.add_argument("file", help="CSV file, kept outside the repository")
    parser.add_argument("--dry-run", action="store_true", help="check the file, change nothing")
    args = parser.parse_args()

    kc = Keycloak(args.namespace)
    try:
        organisations = {o["alias"]: o["id"] for o in kc.admin("GET", "/organizations?max=1000")}
        builtin = {"offline_access", "uma_authorization", "default-roles-" + REALM.lower()}
        roles = {r["name"]: {"id": r["id"], "name": r["name"]} for r in kc.admin("GET", "/roles") if r["name"] not in builtin}
        address = kc.call("GET", "/realms/{}/.well-known/openid-configuration".format(REALM))["issuer"]
    except urllib.error.HTTPError as error:
        sys.exit("Keycloak refused: " + explain(error))
    except urllib.error.URLError as error:
        sys.exit("Cannot reach Keycloak at {}: {}".format(kc.url, error.reason))
    people = read_people(args.file, organisations, roles)

    if args.dry_run:
        for p in people:
            print("would add  {}  {} {}  {}  {}".format(
                p["email"], p["first_name"], p["last_name"], p["organisation"], ", ".join(p["roles"]) or "(no role)"))
        print("\nThe file is correct: {} people. Nothing was created.".format(len(people)))
        return 0

    failed, passwords = 0, []
    for p in people:
        try:
            result, password = add_person(kc, p, organisations, roles)
        except urllib.error.HTTPError as error:
            result, password = "FAILED: " + explain(error), None
        failed += result.startswith(("FAILED", "INCOMPLETE"))
        print("{}  {}".format(p["email"], result))
        if password:
            passwords.append((p["email"], password))
    if passwords:
        print("\nTemporary passwords, shown only now. Send each person their own, privately,\n"
              "and separately from the address:\n")
        for email, password in passwords:
            print("  {}  {}".format(email, password))
        print("\nThey sign in at {} and choose their own\npassword the first time.".format(address.split("/realms/")[0]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
