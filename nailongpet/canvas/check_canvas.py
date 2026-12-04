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
        return "（空）"
    if len(t) <= 12:
        return "{0}（太短；真实令牌通常有几十个字符）".format(t)
    return "{0}...{1}（长度 {2}）".format(t[:4], t[-4:], len(t))


def local_checks(token, is_mock=False):
    problems = []

    if not token:
        problems.append(
            "环境变量 CANVAS_TOKEN 为空或未设置。\n"
            "        PowerShell 可这样设置：$env:CANVAS_TOKEN = \"你的令牌\"\n"
            "        注意：python 必须在同一个终端窗口运行，新窗口会丢失该变量。")

    if token and token != token.strip():
        problems.append(
            "令牌首尾有多余空白（复制时带上了空格或换行）。\n"
            "        请用 .strip() 清理，或重新复制令牌。")

    if token and (token[0] == '"' or token[0] == "'"
                  or token[-1] == '"' or token[-1] == "'"):
        problems.append(
            "令牌外层带了引号，引号也会一起发送。\n"
            "        请去掉引号，或用 token.strip('\"\\'' ) 清理。")

    if token and token.lower().startswith("bearer"):
        problems.append(
            "令牌里已经包含「Bearer」前缀。\n"
            "        程序会自动添加「Bearer 」，这里只保留令牌本身。")

    if token and ("\r" in token or "\n" in token or "\t" in token):
            problems.append("令牌里包含换行或制表符（复制时带入了多余字符）。")

    if token and not token.isascii():
        bad = []
        for c in token:
            if not c.isascii():
                bad.append(c)
        bad = bad[:5]
        problems.append(
            "令牌包含非 ASCII 字符：{0}\n"
            "        粘贴的内容可能不是令牌，而是备注或全角符号。\n"
            "        HTTP 头只支持 ASCII，保留这些字符会导致编码错误。".format(bad))

    if token and len(token) < 20 and not problems and not is_mock:
        problems.append(
            "令牌只有 {0} 个字符；真实 Canvas 令牌通常有 60 个以上字符，\n"
            "        可能只复制了一部分。".format(len(token)))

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
        return None, "网络错误：{0}".format(e.reason)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="",
                    help="Canvas 基础地址，例如 https://your-school.instructure.com")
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
        token_src = "命令行"
    elif env_token:
        token_src = "环境变量"
    elif saved_token:
        token_src = "配置文件"
    else:
        token_src = "未提供"


    is_mock = False
    if "127.0.0.1" in base or "localhost" in base:
        is_mock = True

    print("=" * 60 + "\n1) 本地检查\n" + "=" * 60)
    if base:
        print("  BASE  : " + base)
    else:
        print("  BASE  : （未设置）")
    print("  TOKEN : {0}   （来源：{1}）".format(mask(token), token_src))

    problems = local_checks(token, is_mock)
    if problems:
        number = 1
        for p in problems:
            print("  [{0}] {1}".format(number, p))
            number = number + 1
        print("\n  -> 问题出在令牌本身，请先处理这些，不必继续。")
        return 2
    print("  本地检查没有发现问题")

    if is_mock and token != MOCK_TOKEN:
        print("\n  ! 你正在连接本地模拟服务器，它只接受一个固定令牌：")
        print("    " + MOCK_TOKEN)
        print("    （写在 mock_canvas.py 中，不是你的 Canvas 令牌）")

    print()
    print("=" * 60 + "\n2) 联网检查：GET /api/v1/users/self\n" + "=" * 60)

    try:
        status, body = fetch(base, token)
    except UnicodeEncodeError:
        print("  请求头包含非 ASCII 字符，无法发送。\n  -> 令牌里有中文或全角符号，请重新复制一次。")
        return 2
    except Exception as e:
        print("  请求失败：{0}: {1}".format(type(e).__name__, e))
        return 3

    if status is None:
        print("  HTTP 状态：没有响应")
    else:
        print("  HTTP 状态：{0}".format(status))

    if status is None:
        print("  " + body)
        print("\n  -> 无法连接服务器。请检查基础地址，以及是否需要校园网。")
        return 3

    if status == 404:
        print("  这个接口不可用，正在改用 /api/v1/courses 重试……")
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
            print("  这个令牌属于：{0}（编号={1}，登录名={2}）".format(name, uid, login))
        elif isinstance(data, list):
            print("  可读取 {0} 门课程，令牌有效".format(len(data)))
        else:
            print("  （返回 200，但内容不是预期的 JSON）")

        print("\n  -> 令牌有效，连接正常。可以运行 demo_canvas.py 或打开应用界面。")
        return 0


    print("  服务器返回：" + body[:300])

    if status == 401:
        print("\n  401 = 服务器无法识别令牌。常见原因：\n    1. 令牌已被撤销（在 Canvas 中删除或过期）\n    2. 只复制了一部分，或带入了多余字符\n    3. 基础地址指向另一所学校，令牌不属于那里\n    4. 正在连接本地模拟服务，却粘贴了真实 Canvas 令牌")
        if is_mock:
            print("       -> 这里需要的是：{0}".format(MOCK_TOKEN))
        print("\n  修复方法：在 Canvas 中生成新令牌（设置 -> 新建访问令牌），\n  生成后立即粘贴；不要经过聊天软件转发（可能带上看不见的字符）。")
        return 1

    if status == 403:
        print("\n  403 = 令牌有效但没有权限，或请求过于频繁。\n    1. 查看响应头里的 X-Rate-Limit-Remaining，为 0 表示被限流\n    2. 令牌可能属于另一个账号或另一所学校")
        return 1

    print()
    print("  未预料的状态码 {0}。".format(status))
    return 1


if __name__ == "__main__":
    sys.exit(main())
