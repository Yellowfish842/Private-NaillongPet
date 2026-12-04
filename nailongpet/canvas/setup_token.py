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
        return True, "验证成功：令牌属于 {0}".format(name)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return False, "401：服务器无法识别这个令牌（复制错误、已撤销或学校地址不对）"
        if e.code == 404:
            try:
                url2 = base.rstrip("/") + "/api/v1/courses"
                headers2 = {"Authorization": "Bearer " + token}
                req2 = urllib.request.Request(url2, headers=headers2)
                resp2 = urllib.request.urlopen(req2, timeout=10)
                data = json.loads(resp2.read().decode("utf-8", "replace"))
                return True, "验证成功：可读取 {0} 门课程".format(len(data))
            except Exception:
                pass
        return False, "HTTP {0}".format(e.code)
    except urllib.error.URLError as e:
        return False, "无法连接服务器：{0}".format(e.reason)
    except Exception as e:
        return False, "{0}: {1}".format(type(e).__name__, e)


def show():
    print("配置文件：", token_store.config_path())
    print("状态：", token_store.describe())

    data = token_store.load()
    if data:
        print("文件内容（令牌已隐藏）：")
        safe = dict(data)
        if "token" in safe:
            safe["token"] = token_store.mask(str(safe["token"]))
        print(json.dumps(safe, indent=2, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="",
                    help="Canvas 基础地址，例如 https://your-school.instructure.com")
    ap.add_argument("--token", default="", help="直接传入访问令牌（否则会提示输入）")
    ap.add_argument("--show", action="store_true", help="显示当前配置")
    ap.add_argument("--clear", action="store_true", help="删除当前配置")
    ap.add_argument("--no-verify", action="store_true", help="不联网验证，直接保存")
    args = ap.parse_args()

    if args.show:
        return show()

    if args.clear:
        removed = token_store.clear()
        if removed:
            print("配置已删除")
        else:
            print("本来就没有配置")
        return 0

    print("配置 Canvas 访问令牌\n" + "=" * 56)
    print("配置文件：{0}".format(token_store.config_path()))

    saved_base = token_store.get_base()
    saved_token = token_store.get_token()
    if saved_token:
        print("当前令牌：{0}".format(token_store.mask(saved_token)))
        print("（粘贴新令牌可替换；直接回车则保留）")
    print()


    if args.base:
        base = args.base
        print("[第 1 步] Canvas 基础地址（来自命令行）：{0}".format(base))
    else:
        print("[第 1 步] Canvas 基础地址\n  格式：https://your-school.instructure.com\n  （填写平时登录的网址，不要带 /courses 等后缀）")
        base = ask("基础地址", saved_base)
        if base == saved_base and saved_base:
            print("  （保留原来的基础地址：{0}）".format(saved_base))

    if not base:
        print("没有基础地址，无法继续。")
        return 2


    if args.token:
        token = args.token
        print("\n[第 2 步] 访问令牌（来自命令行）")
        print("  （已收到，长度 {0}）".format(len(token.strip())))
    else:
        print("\n[第 2 步] 输入访问令牌\n在 Canvas 中生成令牌：\n  右上角头像 -> 账户 -> 设置 -> 已批准的集成\n  -> 新建访问令牌 -> 填写用途 -> 生成 -> 立即复制")
        print()

        hint = "粘贴访问令牌（输入时不显示；完成后按回车"
        if saved_token:
            hint = hint + "；直接回车保留 {0}）".format(token_store.mask(saved_token))
        else:
            hint = hint + "）"

        typed = ask_secret(hint)
        if typed.strip():
            token = typed
            print("  （已收到，长度", len(token.strip()), "）", flush=True)
        else:
            token = saved_token
            if token:
                mask_text = token_store.mask(token)
                print("  （未输入新令牌，继续使用 {0}）".format(mask_text))
                print("  如需替换，请重新运行并粘贴新令牌，或使用 --token")

    if not token:
        print("没有访问令牌，无法继续。")
        return 2

    token = token.strip().strip("\ufeff").strip('"').strip("'")
    if not token.isascii():
        print("这个令牌包含非 ASCII 字符（中文或全角符号），请重新复制。")
        return 2


    if not args.no_verify:
        print("\n[第 3 步] 联网验证（最多等待 10 秒）")
        ok, msg = verify(base, token)
        print("  " + msg, flush=True)
        if not ok:
            print("\n[失败] 未保存任何内容。请检查后重试；加 --no-verify 可强制保存。")
            return 1


    path = token_store.save(base_url=base.rstrip("/"), token=token)
    print()
    print("[第 4 步] 已保存：{0}".format(path))
    print("  访问令牌：{0}".format(token_store.mask(token)))
    print("  基础地址：{0}".format(base.rstrip("/")))
    print("\n以后可以直接这样使用，无需再传令牌：\n  from canvas_client import CanvasClient\n  client = CanvasClient()")
    return 0


if __name__ == "__main__":
    sys.exit(main())
