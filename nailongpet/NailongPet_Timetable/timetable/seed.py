"""演示课表：第一次启动先铺一份，让人立刻看到效果，再谈导入。

演示数据的学期起点是"本周往前推三周"，所以不管哪天打开，当前周都是第 4 周，
周一~周五每天都有 3 节课 —— 界面不会一上来就是空的。
"""
from __future__ import annotations

from datetime import date, timedelta

from . import weeks as wk
from .model import Board, Course, Session, Term

# (课程名, 课程代码, 教师, 配色, 学分)
DEMO_COURSES = [
    ("高等数学", "MATH101", "王建国", "奶黄", 5.0),
    ("线性代数", "MATH102", "李雪", "天空", 3.0),
    ("大学英语", "ENG101", "陈静", "薄荷", 3.0),
    ("计算机导论", "CS101", "张鹏", "丁香", 3.0),
    ("数据结构", "CS201", "刘洋", "青瓷", 4.0),
    ("大学物理", "PHY101", "赵明", "焦糖", 4.0),
    ("体育（篮球）", "PE101", "孙强", "苔绿", 1.0),
    ("马克思主义基本原理", "MARX101", "周芳", "砖红", 3.0),
    ("军事理论", "MIL101", "何军", "珊瑚", 2.0),
    ("学术写作（选修）", "WRT201", "郑好", "蜜桃", 2.0),
]

# (课程名, 星期, 开始节, 结束节, 周次, 地点)
DEMO_SESSIONS = [
    ("高等数学", 1, 1, 2, "1-16", "A201"),
    ("大学英语", 1, 3, 4, "1-16", "C302"),
    ("马克思主义基本原理", 1, 5, 6, "1-16", "E101"),
    ("军事理论", 1, 7, 8, "1-4", "E102"),

    ("计算机导论", 2, 1, 2, "1-16", "实验楼301"),
    ("线性代数", 2, 3, 4, "1-16", "B105"),
    ("大学物理", 2, 5, 6, "1-16", "D201"),

    ("数据结构", 3, 1, 2, "1-16", "实验楼302"),
    ("高等数学", 3, 3, 4, "1-16", "A201"),
    ("体育（篮球）", 3, 5, 6, "1-8,10-16", "体育馆"),

    ("线性代数", 4, 1, 2, "1-16", "B105"),
    ("大学英语", 4, 3, 4, "1-16", "C302"),
    ("大学物理", 4, 5, 6, "1-16", "D201"),

    ("高等数学", 5, 1, 2, "1-16", "A201"),
    ("计算机导论", 5, 3, 4, "1-16", "实验楼301"),
    ("数据结构", 5, 5, 6, "1-16", "实验楼302"),

    ("学术写作（选修）", 6, 1, 2, "1-12", "图书馆报告厅"),
]


def demo_term(today: date | None = None) -> Term:
    today = today or date.today()
    start = wk.monday_of(today) - timedelta(days=21)   # 当前周 = 第 4 周
    month = today.month
    if 8 <= month <= 12:
        season = "秋季"
    elif 2 <= month <= 7:
        season = "春季"
    else:
        season = "冬季"
    return Term(name="{0} {1}学期（演示）".format(today.year, season), start=start, weeks=18)


def demo_courses() -> list[Course]:
    return [
        Course(id=index + 1, name=name, code=code, teacher=teacher, color=color,
               credit=credit, note="演示数据", source="demo")
        for index, (name, code, teacher, color, credit) in enumerate(DEMO_COURSES)
    ]


def demo_sessions(courses: list[Course]) -> list[Session]:
    by_name = {course.name: course.id for course in courses}
    teacher_of = {course.name: course.teacher for course in courses}
    sessions: list[Session] = []
    for name, weekday, start, end, weeks_text, location in DEMO_SESSIONS:
        sessions.append(
            Session(
                course_id=by_name.get(name),
                weekday=weekday,
                start_period=start,
                end_period=end,
                weeks=weeks_text,
                location=location,
                teacher=teacher_of.get(name, ""),
                note="",
                source="demo",
            )
        )
    return sessions


def demo_board(today: date | None = None) -> Board:
    term = demo_term(today)
    courses = demo_courses()
    return Board(
        term=term,
        courses=courses,
        sessions=demo_sessions(courses),
        source="demo",
        source_label="演示数据",
        source_detail="内置示例课表，可以直接编辑，也可以导入自己的课表",
        demo=True,
    )
