import argparse
import sys
from datetime import date, timedelta

from . import token_store
from .canvas_client import (CanvasAuthError, CanvasClient, CanvasError,
                           human_due)


def line(ch="=", n=62):
    print(ch * n)


def section(title):
    print()
    line()
    print(title)
    line()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14, help="向后查看多少天（默认 14）")
    args = ap.parse_args()


    line()
    print("配置")
    line()
    print("  " + token_store.describe())
    if not token_store.get_token():
        print("\n  还没有访问令牌，请先运行：python setup_token.py")
        return 2

    try:
        client = CanvasClient()
    except CanvasError as e:
        print()
        print("  客户端初始化失败：" + str(e))
        return 2

    print("  基础地址：" + client.base_url)


    section("1. 当前令牌属于谁")
    try:
        me, _meta = client.me()
        print("  {0}  (id={1}, login={2})".format(
            me.get("name", "?"), me.get("id"), me.get("login_id")))
    except CanvasAuthError:
        print("  401：令牌无效，可能已被撤销或属于另一个 Canvas。\n  请重新生成：Canvas -> 账户 -> 设置 -> 新建访问令牌")
        return 1
    except CanvasError as e:
        print("  无法连接：{0}".format(e))
        print("  请检查基础地址，以及是否需要校园网。")
        return 1


    section("2. 我的课程")
    try:
        courses, meta = client.courses()
    except CanvasError as e:
        print("  读取失败：{0}".format(e))
        return 1

    if not courses:
        print("  （没有课程：令牌可能没有权限，或本学期没有课程）")
        return 0

    for c in courses:
        print("  [{0}] {1}  ({2})".format(
            c.get("id"), c.get("name", "?"), c.get("course_code", "")))
    print("  -- 共 {0} 门课程，{1} 页".format(len(courses), meta["pages"]))


    today = date.today()
    start = (today - timedelta(days=1)).isoformat()
    end = (today + timedelta(days=args.days)).isoformat()

    section("3. {0} 到 {1} 的截止时间和日程".format(start, end))
    try:
        items, meta = client.planner_items(start, end)
    except CanvasError as e:
        print("  读取失败：{0}".format(e))
        items = []

    if not items:
        print("  （这个时间段没有安排）")
    else:
        def when_of(item):
            p = item.get("plannable") or {}
            t = p.get("due_at") or p.get("start_at") or ""
            if t:
                return t
            return "9999"

        names = {"assignment": "作业", "calendar_event": "日程",
                 "quiz": "测验", "discussion_topic": "讨论"}

        for it in sorted(items, key=when_of):
            p = it.get("plannable") or {}
            t = p.get("due_at") or p.get("start_at")
            raw_type = it.get("plannable_type")
            if raw_type in names:
                kind = names[raw_type]
            else:
                kind = raw_type

            print("  [{0}] {1}".format(kind, p.get("title", "?")))
            print("          {0}".format(human_due(t)))
        print("  -- 共 {0} 项，{1} 页".format(len(items), meta["pages"]))


    first = courses[0]
    section("4. 课程「{0}」的文件".format(first.get("name")))
    try:
        files, meta = client.files(first["id"])
        if not files:
            print("  （这门课程没有可访问的文件）")

        count = 0
        for f in files:
            if count >= 10:
                break
            size = f.get("size") or 0
            print("  {0:40s} {1:8.1f} KB".format(
                f.get("display_name", "?"), size / 1024.0))
            count = count + 1

        if len(files) > 10:
            print("  ... 还有 {0} 个".format(len(files) - 10))
    except CanvasError as e:
        print("  读取失败（可能是权限问题）：{0}".format(e))


    section("5. 读取统计")
    print("  数据来源和读取页数在 meta 中：\n    meta['pages']      本次读取页数\n    meta['from_cache'] 是否使用本地缓存\n\n  缓存文件：canvas_cache.db（删除后会重新抓取）")

    section("下一步")
    print("  这些数据可以接入界面：\n    作业页面  <- client.assignments(course_id)\n    提醒      <- client.planner_items(start, end)\n    文件页面  <- client.files(course_id)\n    对话      <- 把以上内容作为上下文交给模型\n\n  没有网络时可设置 client.offline = True，改为读取缓存。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
