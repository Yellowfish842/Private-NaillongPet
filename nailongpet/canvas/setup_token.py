import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request

from . import token_store


def ask(prompt, default=""):
    if default:
        suffix = " [{0}]".format(default)
    else:
        suffix = ""

    try:
        value = input("{0}{1}: ".format(prompt, suffix)).strip()
    except EOFError:
        value = ""

    if value:
        return value
    return default


def ask_secret(prompt):
    if sys.stdin.isatty():
        try:
            return getpass.getpass("{0}: ".format(prompt)).strip()
        except (EOFError, KeyboardInterrupt):
            return ""
    return ask(prompt)


def verify(base, token):
    url = base.rstrip("/") + "/api/v1/users/self"
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers)

    try:
        resp = urllib.request.urlopen(req, timeout=10)
        text = resp.read().decode("utf-8", "replace")
        me = json.loads(text)
        name = me.get("name", "?")
        return True, "Verified: the token belongs to {0}".format(name)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return False, "401: the server does not recognize this token (copy error / revoked / wrong school)"
        if e.code == 404:
            try:
                url2 = base.rstrip("/") + "/api/v1/courses"
                headers2 = {"Authorization": "Bearer " + token}
                req2 = urllib.request.Request(url2, headers=headers2)
                resp2 = urllib.request.urlopen(req2, timeout=10)
                data = json.loads(resp2.read().decode("utf-8", "replace"))
                return True, "Verified: can read {0} courses".format(len(data))
            except Exception:
                pass
        return False, "HTTP {0}".format(e.code)
    except urllib.error.URLError as e:
        return False, "Cannot reach the server: {0}".format(e.reason)
    except Exception as e:
        return False, "{0}: {1}".format(type(e).__name__, e)


def show():
    print("Config file:", token_store.config_path())
    print("Status:", token_store.describe())

    data = token_store.load()
    if data:
        print("File contents (token masked):")
        safe = dict(data)
        if "token" in safe:
            safe["token"] = token_store.mask(str(safe["token"]))
        print(json.dumps(safe, indent=2, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="",
                    help="Canvas base URL, e.g. https://your-school.instructure.com")
    ap.add_argument("--token", default="", help="pass the token directly (otherwise you are prompted)")
    ap.add_argument("--show", action="store_true", help="show the current configuration")
    ap.add_argument("--clear", action="store_true", help="delete the configuration")
    ap.add_argument("--no-verify", action="store_true", help="save without verifying online")
    args = ap.parse_args()

    if args.show:
        return show()

    if args.clear:
        removed = token_store.clear()
        if removed:
            print("configuration deleted")
        else:
            print("there was no configuration anyway")
        return 0

    print("=" * 56)
    print("Configure the Canvas token")
    print("=" * 56)
    print("Config file: {0}".format(token_store.config_path()))

    saved_base = token_store.get_base()
    saved_token = token_store.get_token()
    if saved_token:
        print("Current token: {0}".format(token_store.mask(saved_token)))
        print("(paste a new one to change it; press Enter to keep it)")
    print()


    if args.base:
        base = args.base
        print("[Step 1] Base URL (from the command line): {0}".format(base))
    else:
        print("[Step 1] Canvas base URL")
        print("  Format: https://your-school.instructure.com")
        print("  (the URL you normally log in with; no /courses or similar tail)")
        base = ask("Base URL", saved_base)
        if base == saved_base and saved_base:
            print("  (keeping the existing base URL: {0})".format(saved_base))

    if not base:
        print("No base URL, cannot continue.")
        return 2


    if args.token:
        token = args.token
        print()
        print("[Step 2] Token (from the command line)")
        print("  (received, length {0})".format(len(token.strip())))
    else:
        print()
        print("[Step 2] Enter the token")
        print("Generate a token in Canvas:")
        print("  avatar (top right) -> Account -> Settings -> Approved Integrations (bottom)")
        print("  -> + New Access Token -> any Purpose -> Generate -> copy it right away")
        print()

        hint = "Paste the token (not echoed while typing; press Enter when done"
        if saved_token:
            hint = hint + "; Enter keeps {0})".format(token_store.mask(saved_token))
        else:
            hint = hint + ")"

        typed = ask_secret(hint)
        if typed.strip():
            token = typed
            print("  (received, length", len(token.strip()), ")", flush=True)
        else:
            token = saved_token
            if token:
                mask_text = token_store.mask(token)
                print("  (nothing new entered, keeping {0})".format(mask_text))
                print("  To replace the token, run this again and paste, or use --token")

    if not token:
        print("No token, cannot continue.")
        return 2

    token = token.strip().strip("\ufeff").strip('"').strip("'")
    if not token.isascii():
        print("This token contains non-ASCII characters (Chinese or full-width); copy it again.")
        return 2


    if not args.no_verify:
        print()
        print("[Step 3] Verify online (waits up to 10 seconds; reports failure if unreachable)")
        ok, msg = verify(base, token)
        print("  " + msg, flush=True)
        if not ok:
            print()
            print("[FAILED] Nothing was saved. Check and retry; add --no-verify to force saving.")
            return 1


    path = token_store.save(base_url=base.rstrip("/"), token=token)
    print()
    print("[Step 4] Saved: {0}".format(path))
    print("  token : {0}".format(token_store.mask(token)))
    print("  base  : {0}".format(base.rstrip("/")))
    print()
    print("From now on use it like this; no token argument needed:")
    print("  from canvas_client import CanvasClient")
    print("  client = CanvasClient()")
    return 0


if __name__ == "__main__":
    sys.exit(main())
