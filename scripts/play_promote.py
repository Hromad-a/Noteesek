"""Promote a release from Play internal testing to production (100 % rollout).

Usage: play_promote.py <version-code>
Env:   PLAY_SERVICE_ACCOUNT_JSON  service account key (never printed)

Standard library + openssl only, so the Play key is not exposed to third-party
packages. Copies the release name and "what's new" texts from internal testing.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

PACKAGE = "com.noteesek.app"
API = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{PACKAGE}"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def request(method, url, token=None, body=None, form=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif method == "POST":
        data = b""
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        path = urllib.parse.urlparse(url).path
        sys.exit(f"::error::{method} {path} -> HTTP {e.code}: {detail}")


def access_token() -> str:
    key = json.loads(os.environ["PLAY_SERVICE_ACCOUNT_JSON"])
    now = int(time.time())
    claims = {
        "iss": key["client_email"],
        "scope": "https://www.googleapis.com/auth/androidpublisher",
        "aud": TOKEN_URL,
        "iat": now,
        "exp": now + 600,
    }
    header = {"alg": "RS256", "typ": "JWT"}
    unsigned = b64(json.dumps(header).encode()) + "." + b64(json.dumps(claims).encode())
    with tempfile.NamedTemporaryFile("w") as pem:  # created 0600, auto-deleted
        pem.write(key["private_key"])
        pem.flush()
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", pem.name],
            input=unsigned.encode(),
            capture_output=True,
            check=True,
        ).stdout
    return request("POST", TOKEN_URL, form={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": f"{unsigned}.{b64(signature)}",
    })["access_token"]


def show(label, track):
    for r in track.get("releases", []):
        print(f"{label}: {r.get('name')} codes={r.get('versionCodes')} status={r.get('status')}")


def main():
    code = str(int(sys.argv[1]))
    token = access_token()
    edit = f"{API}/edits/" + request("POST", f"{API}/edits", token, body={})["id"]

    internal = request("GET", f"{edit}/tracks/internal", token)
    production = request("GET", f"{edit}/tracks/production", token)
    show("internal", internal)
    show("production (before)", production)

    source = next((r for r in internal.get("releases", [])
                   if code in r.get("versionCodes", [])), None)
    if source is None:
        sys.exit(f"::error::Version code {code} is not in internal testing.")
    live = [int(c) for r in production.get("releases", []) for c in r.get("versionCodes", [])]
    if live and max(live) >= int(code):
        sys.exit(f"::error::Production already has version code {max(live)}.")

    release = {"versionCodes": [code], "status": "completed"}
    for field in ("name", "releaseNotes"):
        if field in source:
            release[field] = source[field]
    updated = request("PUT", f"{edit}/tracks/production", token,
                      body={"track": "production", "releases": [release]})
    show("production (after)", updated)
    print("Release notes:", [n["language"] for n in release.get("releaseNotes", [])])
    request("POST", f"{edit}:commit", token)
    print("Committed.")


if __name__ == "__main__":
    main()
