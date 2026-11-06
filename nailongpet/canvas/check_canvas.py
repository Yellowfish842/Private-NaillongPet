import argparse
import json
import os
import sys
import urllib.error
import urllib.request


try:
    from . import token_store
except Exception:
    token_store = None

MOCK_TOKEN = "test-token-123"


def mask(t):
    if not t:
        return "(empty)"
    if len(t) <= 12:
        return "{0} (too short; a real token has dozens of characters)".format(t)
    return "{0}...{1} (length {2})".format(t[:4], t[-4:], len(t))


def local_checks(token, is_mock=False):
    problems = []

    if not token:
        problems.append(
            "The CANVAS_TOKEN environment variable is empty or not set.\n"
            "        In PowerShell: $env:CANVAS_TOKEN = \"your-token\"\n"
            "        Note: python must run in the same terminal window; a new window loses it.")

    if token and token != token.strip():
        problems.append(
            "The token has extra whitespace at the ends (a space or newline came along when copying).\n"
            "        Remove it with .strip(), or copy the token again.")

    if token and (token[0] == '"' or token[0] == "'"
                  or token[-1] == '"' or token[-1] == "'"):
        problems.append(
            "The token is wrapped in quotes, and the quotes would be sent as well.\n"
            "        Drop the quotes, or clean it with token.strip('\"\\'').")

    if token and token.lower().startswith("bearer"):
        problems.append(
            "The token already contains the \"Bearer\" prefix.\n"
            "        The code adds \"Bearer \" by itself, so keep only the token.")

    if token and ("\r" in token or "\n" in token or "\t" in token):
        problems.append("The token contains a newline or tab character (extra characters came along when copying).")

    if token and not token.isascii():
        bad = []
        for c in token:
            if not c.isascii():
                bad.append(c)
        bad = bad[:5]
        problems.append(
            "The token contains non-ASCII characters: {0}\n"
            "        What you pasted is probably not the token, maybe a note or full-width symbols.\n"
            "        (HTTP headers are ASCII only; leave this and you will get an encoding error.)".format(bad))

    if token and len(token) < 20 and not problems and not is_mock:
        problems.append(
            "The token is only {0} characters; a real Canvas token is usually 60+ characters,\n"
            "        so you may have copied only part of it.".format(len(token)))

    return problems


def fetch(base, token, path="/api/v1/users/self"):
    url = base.rstrip("/") + path
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "User-Agent": "NailongPet-check/1.0",
    }
    req = urllib.request.Request(url, headers=headers)

    try:
        resp = urllib.request.urlopen(req, timeout=10)
        text = resp.read().decode("utf-8", "replace")
        return resp.status, text
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, body
    except urllib.error.URLError as e:
        return None, "Network error: {0}".format(e.reason)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="",
                    help="Canvas base URL, e.g. https://your-school.instructure.com")
    ap.add_argument("--token", default="")
    args = ap.parse_args()


    if token_store:
        saved_base = token_store.get_base()
        saved_token = token_store.get_token()
    else:
        saved_base = ""
        saved_token = ""

    env_base = os.environ.get("CANVAS_BASE", "")
    env_token = os.environ.get("CANVAS_TOKEN", "")

    base = args.base or env_base or saved_base
    base = base.strip()
    token = args.token or env_token or saved_token

    if args.token:
        token_src = "command line"
    elif env_token:
        token_src = "environment variable"
    elif saved_token:
        token_src = "config file"
    else:
        token_src = "none"


    is_mock = False
    if "127.0.0.1" in base or "localhost" in base:
        is_mock = True

    print("=" * 60)
    print("1) Local checks")
    print("=" * 60)
    if base:
        print("  BASE  : " + base)
    else:
        print("  BASE  : (not set)")
    print("  TOKEN : {0}   (source: {1})".format(mask(token), token_src))

    problems = local_checks(token, is_mock)
    if problems:
        number = 1
        for p in problems:
            print("  [{0}] {1}".format(number, p))
            number = number + 1
        print()
        print("  -> the token itself is the problem; fix that first, no need to go further.")
        return 2
    print("  no problems found locally")

    if is_mock and token != MOCK_TOKEN:
        print()
        print("  ! You are talking to the local mock server, which accepts exactly one token:")
        print("    " + MOCK_TOKEN)
        print("    (hard-coded in mock_canvas.py, not your Canvas token)")

    print()
    print("=" * 60)
    print("2) Live check: GET /api/v1/users/self")
    print("=" * 60)

    try:
        status, body = fetch(base, token)
    except UnicodeEncodeError:
        print("  The request header contains non-ASCII characters, so it cannot be sent at all.")
        print("  -> your token has Chinese or full-width symbols in it; copy it once more.")
        return 2
    except Exception as e:
        print("  Request failed: {0}: {1}".format(type(e).__name__, e))
        return 3

    if status is None:
        print("  HTTP status: no response")
    else:
        print("  HTTP status: {0}".format(status))

    if status is None:
        print("  " + body)
        print()
        print("  -> cannot reach the server. Check BASE and whether the campus network is needed.")
        return 3

    if status == 404:
        print("  This endpoint is unavailable; retrying with /api/v1/courses ...")
        status, body = fetch(base, token, "/api/v1/courses")

    if status == 200:
        try:
            data = json.loads(body)
        except Exception:
            data = None

        if isinstance(data, dict):
            name = data.get("name", "?")
            uid = data.get("id", "?")
            login = data.get("login_id", "?")
            print("  This token belongs to: {0} (id={1}, login={2})".format(name, uid, login))
        elif isinstance(data, list):
            print("  Can read {0} courses, so the token is valid".format(len(data)))
        else:
            print("  (got 200, but the body is not the JSON we expected)")

        print()
        print("  -> the token is valid and the connection works. Run demo_canvas.py or your UI.")
        return 0


    print("  Server said: " + body[:300])

    if status == 401:
        print()
        print("  401 = the server does not recognize this token. Usual causes:")
        print("    1. the token was revoked (deleted in Canvas, or expired)")
        print("    2. part of it is missing, or extra characters came along")
        print("    3. BASE points at another school and the token does not belong there")
        print("    4. you are talking to the local mock but pasted a real Canvas token")
        if is_mock:
            print("       -> this one expects: {0}".format(MOCK_TOKEN))
        print()
        print("  How to fix: generate a new token in Canvas (Settings -> New Access Token),")
        print("  paste it right away; do not forward it through chat apps (invisible characters come along).")
        return 1

    if status == 403:
        print()
        print("  403 = the token is valid but not allowed, or you are being rate-limited.")
        print("    1. check X-Rate-Limit-Remaining in the headers; 0 means rate-limited")
        print("    2. the token may belong to another account or another school")
        return 1

    print()
    print("  Unexpected status code {0}.".format(status))
    return 1


if __name__ == "__main__":
    sys.exit(main())
