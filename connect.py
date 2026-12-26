"""Provision a fresh read-only Fly custom connector from the operator's computer."""
import hashlib
import json
import re
import secrets
import subprocess
import sys
from urllib.parse import urlsplit

ORG = "personal"
SOURCE = "guardian-board"
READER = "connection-guardian"
LABEL = "guardian-reader"


def run(*command, body=None):
    result = subprocess.run(command, input=body, text=True, capture_output=True, timeout=45)
    if result.returncode:
        # Do not log request or response bodies, even on API errors.
        raise SystemExit(f"Fly operation {command[2]} failed (exit {result.returncode}).")
    return result.stdout


def api(path, *opts, body=None):
    data = run("fly", "sprites", "api", "-o", ORG, path,
               "-H", "Sprites-Api-Version: 2026-12-01", *opts, body=body)
    try:
        return json.loads(data)
    except ValueError:
        raise SystemExit("Check the connector list before continuing.")


def main():
    existing = api("/v1/oauth/connections")["connections"]
    if any(SOURCE in (c.get("provider_account_name"), c.get("name")) for c in existing):
        raise SystemExit("Already provisioned. Refusing to change an existing connector.")
    info = run("fly", "sprites", "info", SOURCE, "-o", ORG)
    found = re.search(r"^URL:\s+(https://guardian-board-[a-z0-9-]+\.sprites\.app)/?\s*$", info, re.M)
    if not found or urlsplit(found[1]).scheme != "https":
        raise SystemExit("Could not verify the dedicated provider URL.")
    origin = found[1]
    run("fly", "sprites", "config", "update", READER, "-o", ORG, "--label", LABEL)
    key = secrets.token_urlsafe(32)
    run("fly", "sprites", "exec", "-s", SOURCE, "-o", ORG, "--stdin", "--timeout", "20s",
        "--", "sh", "-c", "umask 077; cat > .board-verifier",
        body=hashlib.sha256(key.encode()).hexdigest() + "\n")
    config = {
        "name": SOURCE, "access_token": key, "base_api_url": origin,
        "description": "Read-only synthetic connection updates",
        "auth_method": "header", "auth_header_prefix": "Bearer",
        "access_policy": {"sprite_labels": [LABEL], "allowed_endpoints": [f"/updates/{i}" for i in range(6)]},
    }
    result = api("/v1/oauth/connections/custom_api", "-X", "POST",
                 "-H", "Content-Type: application/json", "--data-binary", "@-",
                 body=json.dumps(config))
    if not result.get("connection"):
        sys.exit("Verify connector in Fly before proceeding.")
    print("Connector created. Verify access from the reader before running the demo.")


if __name__ == "__main__":
    main()
