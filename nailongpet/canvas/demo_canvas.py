import threading

from .canvas_client import CanvasClient, CanvasAuthError, human_due
from .mock_canvas import make_server, TOKEN

PORT = 8799
BASE = "http://127.0.0.1:" + str(PORT)


def line(char="=", n=66):
    print(char * n)


def section(text):
    line(); print(text); line()


def main():
    server = make_server(PORT)
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()

    try:
        section("1) 课程（模拟服务每页返回 2 门，客户端需要翻页）")
        client = CanvasClient(BASE, token=TOKEN, cache_path="canvas_cache.db")
        courses, meta = client.courses()
        print("读取到 {0} 门课程，{1} 页，来自缓存：{2}".format(
            len(courses), meta["pages"], meta["from_cache"]))
        for c in courses:
            print("  - [{0}] {1} ({2})".format(c["id"], c["name"], c["course_code"]))

        section("2) 作业（截止时间与提交状态）")
        assignments, meta = client.assignments(101)
        print("{0} 项作业，{1} 页".format(len(assignments), meta["pages"]))

        mark_map = {"unsubmitted": "未提交", "submitted": "已提交", "graded": "已评分"}
        for a in assignments:
            sub = a.get("submission") or {}
            state = sub.get("workflow_state")
            if state in mark_map:
                mark = mark_map[state]
            else:
                mark = "未知"
            print("  - {0:26s} 截止 {1}  [{2}]".format(
                a["name"], human_due(a.get("due_at")), mark))

        line()
        print("3) 日程视图（一次读取作业和日历事件）")
        line()
        items, meta = client.planner_items("2026-10-01", "2026-10-31")
        print("{0} 项，{1} 页".format(len(items), meta["pages"]))
        for it in items:
            p = it.get("plannable", {})
            when = p.get("due_at") or p.get("start_at")
            print("  - [{0:15s}] {1:26s} {2}".format(
                it.get("plannable_type", "?"), p.get("title", "?"), human_due(when)))

        line()
        print("4) 错误处理：故意使用错误令牌")
        line()
        bad = CanvasClient(BASE, token="wrong-token", cache_path=None)
        try:
            bad.courses()
            print("  意外：没有抛出错误")
        except CanvasAuthError as e:
            print("  捕获 CanvasAuthError：", e)

        line()
        print("5) 离线兜底：只读取缓存")
        line()
        client.offline = True
        cached_courses, meta2 = client.courses()
        print("离线仍读取到 {0} 门课程，来自缓存：{1}".format(
            len(cached_courses), meta2["from_cache"]))
        client.close()

    finally:
        server.shutdown()
        server.server_close()

    print()
    print("演示结束。正式使用时请把基础地址改成学校地址，并换用真实访问令牌。")


if __name__ == "__main__":
    main()
