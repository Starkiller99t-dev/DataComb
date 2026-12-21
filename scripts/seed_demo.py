"""Give a fresh local checkout something to look at: a demo account with the sample messy file already uploaded.

For local development and Codespaces only. The password is public, so this refuses to talk to anything but localhost.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = os.environ.get("TDB_API", "http://127.0.0.1:8000")
EMAIL = "demo@example.com"
PASSWORD = "demo-password-123"
SAMPLE = Path(__file__).resolve().parent.parent / "evaluation" / "data" / "sample_sales_messy.csv"


def call(method: str, path: str, *, token: str | None = None, body: bytes | None = None, ctype: str | None = None):
    req = urllib.request.Request(BASE + path, data=body, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (host is checked below)
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def main() -> int:
    if urllib.parse.urlparse(BASE).hostname not in ("127.0.0.1", "localhost"):
        print("seed_demo.py only runs against a local server.")
        return 1
    for _ in range(60):
        try:
            if call("GET", "/api/health")[0] == 200:
                break
        except OSError:
            time.sleep(0.5)
    else:
        print("API did not come up.")
        return 1

    creds = json.dumps({"email": EMAIL, "password": PASSWORD}).encode()
    status, data = call("POST", "/api/auth/register", body=creds, ctype="application/json")
    if status != 201:
        status, data = call("POST", "/api/auth/login", body=creds, ctype="application/json")
    if status not in (200, 201) or not data:
        print("Could not create or sign in the demo account (registration may be disabled).")
        return 1
    token = data["access_token"]

    if not call("GET", "/api/datasets", token=token)[1]:
        boundary = uuid.uuid4().hex
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{SAMPLE.name}\"\r\n"
                   "Content-Type: text/csv\r\n\r\n").encode() + SAMPLE.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        status, _ = call("POST", "/api/datasets", token=token, body=payload, ctype=f"multipart/form-data; boundary={boundary}")
        print("Uploaded the sample file." if status == 202 else f"Sample upload failed ({status}).")
    print(f"Demo account:  {EMAIL}  /  {PASSWORD}   (local only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
