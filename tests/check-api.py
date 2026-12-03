#!/usr/bin/env python3
"""Exercise a disposable Headwind panel through its HTTP APIs."""
import argparse
import hashlib
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request


def client(base_url):
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )

    def request(method, path, payload=None, timeout=10):
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"{base_url}/rest/{path}", body, method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with opener.open(req, timeout=timeout) as response:
            result = json.load(response)
        if result.get("status") != "OK":
            raise ValueError(f"{method} {path.split('/')[-1]} returned an application error")
        return result.get("data")

    return request


def password_hash(password):
    return hashlib.md5(password.encode(), usedforsecurity=False).hexdigest().upper()


def login(request, password):
    return request("POST", "public/auth/login", {
        "login": "admin", "password": password_hash(password),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("fresh", "restart", "legacy", "migrated"))
    parser.add_argument("--url", default="http://127.0.0.1:18080")
    parser.add_argument("--device", default="hmdm-image-test")
    parser.add_argument("--check-idle-poll", action="store_true")
    args = parser.parse_args()
    password = os.environ["TEST_ADMIN_PASSWORD"]
    new_database = args.phase in {"fresh", "legacy"}
    request = client(args.url)
    deadline = time.monotonic() + 180
    while True:
        try:
            request("GET", "public/auth/options")
            break
        except (urllib.error.URLError, OSError, ValueError):
            if time.monotonic() > deadline:
                raise RuntimeError("Panel API was unavailable after 180 seconds") from None
            time.sleep(2)

    if new_database:
        initial = login(request, "admin")
        if not initial or not initial.get("passwordReset"):
            raise RuntimeError("The first admin login did not require a password reset")
        token = initial["passwordResetToken"]
        try:
            request("GET", f"public/passwordReset/settings/{token}")
            request("POST", "public/passwordReset/reset", {
                "passwordResetToken": token, "newPassword": password_hash(password),
            })
        except (urllib.error.URLError, ValueError):
            raise RuntimeError("The admin password reset failed") from None
        request = client(args.url)
        print("Default admin login and required password reset passed", flush=True)

    user = login(request, password)
    if not user or user.get("passwordReset"):
        raise RuntimeError("The replacement admin password did not establish a session")
    current = request("GET", "private/users/current")
    if not current or current.get("login") != "admin":
        raise RuntimeError("Authenticated request did not return the admin account")
    print("Admin session and authenticated API passed", flush=True)

    if new_database:
        request("PUT", "private/devices", {
            "configurationId": 1, "number": args.device, "description": "Docker migration fixture",
        })
    device = request("GET", f"private/devices/number/{args.device}")
    if not device or device.get("description") != "Docker migration fixture":
        raise RuntimeError("The device fixture or its description is missing")

    sync = request("GET", f"public/sync/configuration/{args.device}")
    if not isinstance(sync, dict) or not sync.get("applications"):
        raise RuntimeError("Sync did not return the enrolled device's applications")
    print("Enrolled-device configuration sync passed", flush=True)

    if args.phase != "legacy":
        if sync.get("pushOptions") != "polling":
            raise RuntimeError("Sync did not advertise long polling")
        request("POST", f"private/devices/{device['id']}/applicationSettings/notify")
        messages = request("GET", f"notification/polling/{args.device}", timeout=75)
        if not isinstance(messages, list) or not any(
            message.get("messageType") == "appConfigUpdated" for message in messages
        ):
            raise RuntimeError("Long polling did not deliver the queued app settings notification")
        print("Enrolled-device long polling delivered a queued notification", flush=True)
        if args.check_idle_poll:
            started = time.monotonic()
            try:
                request("GET", f"notification/polling/{args.device}", timeout=75)
            except urllib.error.HTTPError as error:
                if error.code != 500 or time.monotonic() - started < 45:
                    raise
                error.close()
            else:
                raise RuntimeError("Idle polling did not reach the upstream timeout")
            print("Idle poll reached the upstream timeout handled by launcher 6.40", flush=True)


if __name__ == "__main__":
    main()
