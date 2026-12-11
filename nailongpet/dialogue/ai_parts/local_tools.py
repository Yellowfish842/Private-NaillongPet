"""本地工具集（四个梯队）：定义 + 执行体，注册表合并进 ai_parts/tools.py。

第一梯队（项目现成数据，接上就用）
    search_materials  资料库检索（NailongPet_Materials 的 SQLite + 关键词打分）
    get_schedule      课表查询（NailongPet_Timetable 的 Service/Board）
第二梯队（环境感知）
    get_current_time  当前日期时间（模型自己不知道今天是几号星期几）
    get_weather       天气（Open-Meteo，免费无密钥）
第三梯队（严谨与知识）
    calculator        AST 白名单求值的精确计算器（杜绝口算错误）
    run_python        隔离子进程执行 Python 代码（计算/日期推算/文本处理）
    dict_lookup       英文词典（FreeDictionary API，免费）
    wiki_summary      百科摘要（Wikipedia REST；大陆网络可能不可达，
                      失败时自动建议模型改用 web_search）
第四梯队（长期个性化）
    remember / recall 长期记忆（config_dir/memory.db，SQLite kv）

服务注入：app.py 启动时 set_services() 注入主界面用的同一批实例
（同一份数据、同一套备份策略）；未注入（如 python -m nailongpet.dialogue
独立运行）时懒加载默认实例。拿不到服务一律返回人话降级文案——
工具永不抛异常，与 tools.py 注册表的约定一致。
"""
import ast
import math
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from urllib.parse import quote

try:
    import requests
except ImportError:          # 缺库时推迟到调用时报人话错误
    requests = None

WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# ---------------------------------------------------------------------------
# 服务注入与懒加载
# ---------------------------------------------------------------------------

_UNSET = object()
_injected = {"materials": _UNSET, "timetable": _UNSET}


def set_services(materials, timetable):
    """app.py 启动时注入运行中的服务实例（可为 None 表示模块没加载）。"""
    _injected["materials"] = materials
    _injected["timetable"] = timetable


def get_materials_service():
    """资料库服务；拿不到返回 None（调用方给降级文案）。"""
    if _injected["materials"] is _UNSET:
        try:
            from ...NailongPet_Materials.materials.api import get_service
            _injected["materials"] = get_service()
        except Exception:
            _injected["materials"] = None
    return _injected["materials"]


def get_timetable_service():
    """课表服务；拿不到返回 None。"""
    if _injected["timetable"] is _UNSET:
        try:
            from ...NailongPet_Timetable.timetable.service import TimetableService
            _injected["timetable"] = TimetableService()
        except Exception:
            _injected["timetable"] = None
    return _injected["timetable"]


# ---------------------------------------------------------------------------
# 第一梯队：资料库检索 / 课表
# ---------------------------------------------------------------------------

def _tool_search_materials(args, config):
    """search_materials 执行体：查用户上传的课件资料。"""
    query = str(args.get("query") or "").strip()
    if not query:
        return None
    svc = get_materials_service()
    if svc is None:
        return "资料库模块没有加载，无法检索。请凭已有知识回答。"
    try:
        hits = svc.search_hits(query, limit=5)
    except Exception as e:
        return ("资料库检索失败（%s）。可换一个关键词重试，或改用 "
                "web_search；都不行再凭已有知识回答并注明。" % e)
    if not hits:
        return ("资料库里没有找到与「%s」相关的资料。可以换更核心的关键词"
                "再试一次，或凭已有知识回答并注明出处不是课件。" % query)
    lines = ["【资料库检索结果 · %s】" % query]
    for i, hit in enumerate(hits, 1):
        lines.append("%d. 《%s》（%s）" % (i, hit.get("title", ""),
                                          hit.get("course", "")))
        snippet = re.sub(r"\s+", " ", str(hit.get("snippet") or "")).strip()
        if snippet:
            lines.append("   %s" % snippet[:500])
        path = str(hit.get("path") or "")
        if path:
            lines.append("   文件：%s" % path)
    lines.append("（以上是用户自己的课件资料摘录，回答时优先依据这些内容，"
                 "引用时注明出自《标题》；资料没覆盖的部分再凭已有知识补充。）")
    return "\n".join(lines)


def _parse_schedule_day(raw):
    """date 参数：today/今天 / tomorrow/明天 / 后天 / YYYY-MM-DD；无效返回 None。"""
    text = str(raw or "").strip().lower()
    if text in ("", "today", "今天"):
        return date.today()
    if text in ("tomorrow", "明天"):
        return date.today() + timedelta(days=1)
    if text in ("day after tomorrow", "后天"):
        return date.today() + timedelta(days=2)
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _schedule_line(board, session):
    """一节课压成一行：08:00-09:40（第1-2节）课程名 @地点（教师：X）。"""
    teacher = str(session.teacher or "").strip()
    if not teacher:
        course = board.course_of(session)
        teacher = str(getattr(course, "teacher", "") or "") if course else ""
    line = "%s（%s）%s" % (board.period_text(session),
                           board.period_label(session),
                           board.course_name(session))
    location = str(session.location or "").strip()
    if location:
        line += " @%s" % location
    if teacher:
        line += "（教师：%s）" % teacher
    return line


def _week_text(board, week):
    """周次描述：label 是日期区间时补上「第 X 周」，避免只见区间不见周数。"""
    label = str(board.week_label(week) or "").strip()
    if "第" in label and "周" in label:
        return label
    return "第 %d 周（%s）" % (week, label) if label else "第 %d 周" % week


def _format_schedule_day(board, day):
    week = board.current_week(day)
    sessions = board.sessions_of_day(day)
    lines = ["【课表 · %s（%s，%s）】" % (
        day.isoformat(), WEEKDAY_NAMES[day.isoweekday() - 1],
        _week_text(board, week))]
    if not sessions:
        lines.append("这一天没有安排课程。")
    for s in sessions:
        lines.append(_schedule_line(board, s))
    if day == date.today():
        upcoming = board.next_class(datetime.now())
        if upcoming is not None:
            session, moment = upcoming
            lines.append("下一节课：%s %s %s" % (
                moment.strftime("%m-%d %H:%M"), board.course_name(session),
                board.period_text(session)))
        elif sessions:
            lines.append("今天的课都上完了。")
    return "\n".join(lines)


def _format_schedule_week(board, week):
    total = board.total_weeks()
    if week < 1 or week > total:
        return "第 %d 周超出学期范围（共 %d 周）。" % (week, total)
    dates = board.week_dates(week)
    day_map = board.day_map(week)
    lines = ["【课表 · %s（%s ~ %s）】" % (
        _week_text(board, week), dates[0].isoformat(), dates[-1].isoformat())]
    for weekday in range(1, 8):
        sessions = day_map.get(weekday) or []
        if not sessions:
            continue
        lines.append("%s（%s）：" % (WEEKDAY_NAMES[weekday - 1],
                                     dates[weekday - 1].isoformat()))
        for s in sessions:
            lines.append("  " + _schedule_line(board, s))
    if len(lines) == 1:
        lines.append("这一周没有安排课程。")
    return "\n".join(lines)


def _tool_get_schedule(args, config):
    """get_schedule 执行体：按天或按周查课表。"""
    svc = get_timetable_service()
    if svc is None:
        return "课表模块没有加载，无法查询。请告诉用户暂时查不到课表。"
    try:
        board = svc.board()
    except Exception as e:
        return "课表读取失败（%s）。" % e
    week_arg = args.get("week")
    if week_arg is not None and not str(args.get("date") or "").strip():
        try:
            week = int(week_arg)
        except (TypeError, ValueError):
            return "week 参数无效（给 1~%d 的整数）。" % board.total_weeks()
        return _format_schedule_week(board, week)
    day = _parse_schedule_day(args.get("date"))
    if day is None:
        return ("date 参数无效：用 today、tomorrow 或 YYYY-MM-DD；"
                "查整周用 week 参数（第几周）。")
    try:
        return _format_schedule_day(board, day)
    except Exception as e:
        return "课表整理失败（%s）。" % e


# ---------------------------------------------------------------------------
# 第二梯队：时间 / 天气
# ---------------------------------------------------------------------------

def _tool_get_current_time(args, config):
    """get_current_time 执行体：报当前日期、星期、时间。"""
    now = datetime.now()
    lines = ["现在是 %s %s %s。" % (
        now.strftime("%Y年%m月%d日"),
        WEEKDAY_NAMES[now.isoweekday() - 1],
        now.strftime("%H:%M"))]
    try:
        svc = get_timetable_service()
        if svc is not None:
            board = svc.board()
            term_name = str(getattr(board.term, "name", "") or "").strip()
            prefix = ("%s " % term_name) if term_name else ""
            week = board.current_week(now.date())
            lines.append("教学周：%s%s，今天是%s。" % (
                prefix, _week_text(board, week),
                WEEKDAY_NAMES[now.isoweekday() - 1]))
    except Exception:
        pass                       # 课表不可用不影响报时间
    lines.append("回答「今天/明天/这几天」类问题时以此为准。")
    return "\n".join(lines)


# WMO 天气码 → 中文（覆盖常用段）
_WMO_CODES = {
    0: "晴", 1: "基本晴", 2: "局部多云", 3: "阴",
    45: "有雾", 48: "雾凇",
    51: "轻毛毛雨", 53: "毛毛雨", 55: "浓毛毛雨",
    56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "雷阵雨伴冰雹",
}


def _wmo_text(code):
    try:
        return _WMO_CODES.get(int(code), "天气码 %s" % code)
    except (TypeError, ValueError):
        return ""


# 风向角（气象来向，0°=北）→ 八方位中文风名
_WIND_DIRS = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")


def _wind_text(deg, speed):
    """风向角 + 风速 → 「北风11km/h」；数值缺失时尽量给能给的。"""
    try:
        spd = float(speed)
    except (TypeError, ValueError):
        spd = 0.0
    try:
        name = _WIND_DIRS[int(((float(deg) + 22.5) % 360) // 45)]
    except (TypeError, ValueError):
        name = ""
    return "%s风%.0fkm/h" % (name, spd)


def _hourly_lines(hourly, day):
    """Open-Meteo hourly 数据 → 目标日期逐小时预报文本（每天 ≤24 行）。

    查今天时从当前小时起（过去时段无意义）；查未来超预报范围返回
    人话提示，模型据此降级。逐小时明细是「天气具体到小时」类问题
    的直接答案来源（2026-12-07 质量升级：此前工具只回日级
    min/max，模型拿不到分时数据，回答质量明显低于能直接抓取
    Open-Meteo hourly 接口的 Agent）。
    """
    times = [str(t) for t in (hourly.get("time") or [])]
    prefix = day.isoformat()
    idx = [i for i, t in enumerate(times) if t.startswith(prefix)]
    if day == date.today():
        now_h = datetime.now().hour
        idx = [i for i in idx
               if len(times[i]) >= 13 and int(times[i][11:13]) >= now_h]
    if not idx:
        return ["（%s 没有逐小时数据——超出预报范围，可改用 web_search"
                " 搜索「%s天气」。）" % (prefix, prefix)]

    def _seq(key):
        return hourly.get(key) or []

    def _num(key, i):
        try:
            return float(_seq(key)[i])
        except (TypeError, ValueError, IndexError):
            return None

    def _at(key, i):
        seq = _seq(key)
        return seq[i] if i < len(seq) else None

    lines = ["【%s（%s）逐小时预报】" % (
        prefix, WEEKDAY_NAMES[day.isoweekday() - 1])]
    for i in idx[:24]:
        hour = times[i][11:16] if len(times[i]) >= 16 else times[i]
        temp = _num("temperature_2m", i)
        feels = _num("apparent_temperature", i)
        prob = _num("precipitation_probability", i)
        rain = _num("precipitation", i)
        row = "%s %s" % (hour, _wmo_text(_at("weather_code", i)))
        if temp is not None:
            row += " %.0f℃" % temp
        if feels is not None:
            row += "（体感%.0f℃）" % feels
        if prob is not None:
            row += " 降水概率%.0f%%" % prob
        if rain is not None:
            row += " 雨量%gmm" % rain
        row += " " + _wind_text(_at("wind_direction_10m", i),
                                _at("wind_speed_10m", i))
        lines.append(row)
    lines.append("（逐小时为数值预报，起报有固定时点，降水时段可能有"
                 "一两个小时摆动；可把以上数据整理成表格回答用户。）")
    return lines


def _tool_get_weather(args, config):
    """get_weather 执行体：Open-Meteo 地理编码 + 实况/三日概况/逐小时。

    date（今天/明天/后天/YYYY-MM-DD）圈定目标日；hourly=true 时附带
    目标日逐小时明细（温度/体感/降水概率/雨量/风向风速）。模型问
    「明天天气具体到小时」→ date=tomorrow + hourly=true 一次拿全。
    """
    if requests is None:
        return ("缺少 requests 库，天气查询不可用。可改用 web_search 搜"
                "「%s 天气」，再不行凭已有知识回答并注明。" % name)
    location = (str(args.get("location") or "").strip()
                or str(config.get("weather_location") or "杭州"))
    day = _parse_schedule_day(args.get("date"))
    if day is None:
        return ("date 参数无效：用 today/tomorrow/后天/YYYY-MM-DD，"
                "或不填查今天。")
    hourly_flag = args.get("hourly")
    if not isinstance(hourly_flag, bool):
        hourly_flag = str(hourly_flag or "").strip().lower() in (
            "true", "1", "yes", "on", "y")
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": location, "count": 1, "language": "zh",
                    "format": "json"},
            timeout=(5, 8)).json()
    except Exception as e:
        return ("天气查询失败（%s）。涉及具体天气的问题可改用 web_search "
                "搜索「%s 天气」。" % (e, location))
    results = (geo or {}).get("results") or []
    if not results:
        return ("没有找到城市「%s」，换更标准的城市名再试一次；"
                "也可以用 web_search 搜索。" % location)
    spot = results[0]
    name = spot.get("name") or location
    # 预报天数：默认 2（今天+明天）；要逐小时或查后天及更晚时拉长范围
    # （Open-Meteo 上限 7 天，16 天档只有日级，不取）
    horizon = max(2, min(7, (day - date.today()).days + 2))
    params = {
        "latitude": spot.get("latitude"),
        "longitude": spot.get("longitude"),
        "current": "temperature_2m,apparent_temperature,"
                   "relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,"
                 "temperature_2m_min,precipitation_probability_max",
        "timezone": "auto", "forecast_days": horizon,
    }
    if hourly_flag:
        params["hourly"] = ("temperature_2m,apparent_temperature,"
                            "precipitation_probability,precipitation,"
                            "weather_code,wind_speed_10m,"
                            "wind_direction_10m")
    try:
        data = requests.get("https://api.open-meteo.com/v1/forecast",
                            params=params, timeout=(5, 8)).json()
    except Exception as e:
        return ("天气查询失败（%s）。涉及具体天气的问题可改用 web_search "
                "搜索「%s 天气」。" % (e, name))
    try:
        current = data["current"]
        daily = data["daily"]
        now_text = "%s，%.1f°C（体感 %.1f°C），湿度 %s%%，风速 %.0f km/h" % (
            _wmo_text(current.get("weather_code")),
            float(current.get("temperature_2m")),
            float(current.get("apparent_temperature")),
            current.get("relative_humidity_2m"),
            float(current.get("wind_speed_10m") or 0))
        lines = ["【%s天气】现在：%s" % (name, now_text)]
        labels = ("今天", "明天", "后天")
        for i in range(min(3, len(daily.get("time") or []))):
            lines.append("%s（%s）：%.0f~%.0f°C，%s，降水概率 %s%%" % (
                labels[i], daily["time"][i],
                float(daily["temperature_2m_min"][i]),
                float(daily["temperature_2m_max"][i]),
                _wmo_text(daily["weather_code"][i]),
                (daily.get("precipitation_probability_max")
                 or [""] * 3)[i]))
        if hourly_flag:
            lines.extend(_hourly_lines(data.get("hourly") or {}, day))
        return "\n".join(lines)
    except (KeyError, TypeError, ValueError, IndexError) as e:
        return ("天气数据解析失败（%s）。可改用 web_search 搜「%s 天气」。"
                % (e, name))


# ---------------------------------------------------------------------------
# 第三梯队：计算 / Python / 词典 / 百科
# ---------------------------------------------------------------------------

_CALC_FUNCS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "log": math.log, "log2": math.log2, "log10": math.log10,
    "exp": math.exp, "abs": abs, "round": round,
    "floor": math.floor, "ceil": math.ceil,
    "factorial": math.factorial, "gcd": math.gcd,
    "degrees": math.degrees, "radians": math.radians,
    "pow": pow, "min": min, "max": max, "sum": sum,
}
_CALC_NAMES = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf}


def _calc_node(node):
    """AST 白名单求值：数字 / 四则与乘方 / 指定函数 / 常量，其余全拒。"""
    if isinstance(node, ast.Expression):
        return _calc_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            return node.value
        raise ValueError("只支持数字")
    if isinstance(node, ast.Name):
        if node.id in _CALC_NAMES:
            return _CALC_NAMES[node.id]
        raise ValueError("不认识的符号「%s」" % node.id)
    if isinstance(node, ast.UnaryOp):
        value = _calc_node(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +value
        if isinstance(node.op, ast.USub):
            return -value
        raise ValueError("不支持的一元运算")
    if isinstance(node, ast.BinOp):
        left, right = _calc_node(node.left), _calc_node(node.right)
        op = type(node.op)
        if op is ast.Add:
            return left + right
        if op is ast.Sub:
            return left - right
        if op is ast.Mult:
            return left * right
        if op is ast.Div:
            return left / right
        if op is ast.FloorDiv:
            return left // right
        if op is ast.Mod:
            return left % right
        if op is ast.Pow:
            if isinstance(left, int) and isinstance(right, int) and right != 0 \
                    and abs(right) * math.log10(max(abs(left), 2)) > 10000:
                raise ValueError("数值过大")
            return left ** right
        raise ValueError("不支持的运算符")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) \
                or node.func.id not in _CALC_FUNCS:
            raise ValueError("不支持的函数")
        if node.keywords:
            raise ValueError("不支持关键字参数")
        operands = [_calc_node(arg) for arg in node.args]
        if node.func.id == "factorial" and operands \
                and isinstance(operands[0], int) and operands[0] > 10000:
            raise ValueError("数值过大")
        return _CALC_FUNCS[node.func.id](*operands)
    raise ValueError("不支持的表达式")


def _tool_calculator(args, config):
    """calculator 执行体：精确算术，模型不许心算。"""
    raw = str(args.get("expression") or "").strip()
    if not raw:
        return None
    expr = raw.replace("×", "*").replace("÷", "/").replace("^", "**")
    try:
        value = _calc_node(ast.parse(expr, mode="eval"))
    except (ValueError, ZeroDivisionError, OverflowError, SyntaxError,
            TypeError) as e:
        # TypeError：函数参数个数/类型不对（模型常写 sum(1,2)、pow(2) 等），
        # 归到「无法计算」给改写提示，而不是落到调用方的通用 invalid_msg
        # （那会误报成「缺少 expression 参数」，把模型带偏）（2026-12-03）
        return ("表达式「%s」无法计算（%s）。请用 Python 语法改写"
                "（乘方 **、开方 sqrt()、对数 log()）后重试。" % (raw, e))
    if isinstance(value, complex):
        return "「%s」= %s（复数）" % (raw, value)
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            value = int(value)
        else:
            value = round(value, 10)
    return "「%s」= %s" % (raw, value)


_PY_TIMEOUT_S = 30          # 子进程执行上限（秒，2026-12-10 起允许联网，
#                            给接口请求留余量）
_PY_OUTPUT_CHARS = 3000     # 回传给模型的输出上限（字符）

# run_python 真实环境清单（2026-12-10）：此前工具描述只说「png 等可生成」，
# 模型默认 matplotlib 可用，实测连续 3 轮 ModuleNotFoundError 后降级手写
# SVG 硬算坐标，画错下标连错 4 轮。经验：harness 必须把沙箱的真实能力
# 如实喂给模型——这里进程内探测一次已安装的关键库，拼进工具描述。
_ENV_PROBE_SNIPPET = (
    "import importlib.util as u;"
    "print(','.join(m for m in ('matplotlib','numpy','scipy','pandas',"
    "'sympy','PIL','docx','pptx','xlsxwriter','fpdf','pypdf') "
    "if u.find_spec(m)))"
)
_ENV_HINT_CACHE = {}


def python_env_hint():
    """一句话环境说明（供 run_python 工具描述）：可用库 + 硬约束。"""
    if "hint" in _ENV_HINT_CACHE:
        return _ENV_HINT_CACHE["hint"]
    libs = ""
    try:
        import subprocess
        import sys
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-c", _ENV_PROBE_SNIPPET],
            capture_output=True, text=True, timeout=8,
            stdin=subprocess.DEVNULL)
        libs = (proc.stdout or "").strip()
    except Exception:
        libs = ""
    if libs:
        hint = ("沙箱环境：Python 已装 %s；可用 requests 联网（务必给 "
                "timeout，如 requests.get(url, timeout=15)，适合调公开 "
                "API/取数据/下载文件）；无 pip（缺库不要硬试，换库或换"
                "方案）；matplotlib 画图先 matplotlib.use('Agg')，"
                "保存 png 即作为附件展示给用户。" % libs)
    else:
        hint = ("沙箱环境：requests 可用（联网务必给 timeout）、无 pip；"
                "先 import 探测需要的库，缺库就换方案，不要反复重试。")
    _ENV_HINT_CACHE["hint"] = hint
    return hint


# ---------------- run_python 产物文件收集（2026-11-29） ----------------
# 子进程 cwd 固定为专用输出目录；执行前后对目录做快照，新出现/变化的
# 文件即「产物」，作为附件卡片展示给用户（点击用系统程序打开）。
# 目录由桌宠自己管理：TTL 过期自动清理，重开会话卡片仍可点开。
_RUN_FILES_CAP = 10            # 一次最多收集几个产物
_RUN_OUTPUT_TTL_DAYS = 7       # 产物文件保留天数


def run_output_dir():
    """run_python 专用产物目录：config_dir/run_outputs（懒创建+TTL 清理）。"""
    from .. import ai_config
    d = ai_config._config_dir() / "run_outputs"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    import time
    now = time.time()
    try:
        for old in d.iterdir():
            try:
                if old.is_file() and not old.name.startswith(".") \
                        and now - old.stat().st_mtime > _RUN_OUTPUT_TTL_DAYS * 86400:
                    old.unlink()
            except OSError:
                continue
    except OSError:
        pass
    return d


def _snapshot_dir(d):
    """目录快照：name → (mtime_ns, size)；隐藏文件不算。"""
    snap = {}
    try:
        for p in d.iterdir():
            try:
                if p.is_file() and not p.name.startswith("."):
                    st = p.stat()
                    snap[p.name] = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
    except OSError:
        pass
    return snap


def _diff_products(before, after):
    """执行后新增或内容变化的文件名（按修改时间新→旧）。纯函数。

    中间文件按命名约定剔除（见 is_scratch_name）：草稿数据、临时图
    不再混进用户可见的附件（2026-12-11 用户反馈"回答里混与话题无关
    的中间文件"）。
    """
    names = [n for n, v in after.items()
             if before.get(n) != v and not is_scratch_name(n)]
    names.sort(key=lambda n: after[n][0], reverse=True)
    return names[:_RUN_FILES_CAP]


# 中间文件命名约定：这类文件是代码跑出来的"半成品"（草稿数据、临时
# 图、断点文件），不配出现在用户面前。工具描述也照此约定引导模型。
_SCRATCH_PREFIXES = ("_", "tmp_", "temp_", "scratch_")
_SCRATCH_EXTS = (".tmp", ".temp", ".part", ".pyc", ".swp",
                 ".crdownload", ".download")


def is_scratch_name(name):
    """是否中间/临时文件：_ / tmp_ / temp_ / scratch_ 前缀，或明显临时后缀。"""
    n = str(name or "")
    return n.startswith(_SCRATCH_PREFIXES) or n.lower().endswith(_SCRATCH_EXTS)


def _human_size(n):
    if n >= 1048576:
        return "%.1f MB" % (n / 1048576)
    if n >= 1024:
        return "%.1f KB" % (n / 1024)
    return "%d B" % n


def parse_generated_files(result_text):
    """从 run_python 结果文本解析【已生成的文件】段落里的绝对路径。"""
    paths, in_section = [], False
    for line in (result_text or "").splitlines():
        s = line.strip()
        if s.startswith("【已生成的文件"):
            in_section = True
            continue
        if not in_section:
            continue
        if not s:
            if paths:
                break                    # 段落结束（收集过内容后再遇空行）
            continue
        if s.startswith("- "):
            item = s[2:]
            # 剥掉末尾「（大小）」说明（全角/半角括号都兼容）
            if item.endswith("）") and "（" in item:
                item = item.rsplit("（", 1)[0].rstrip()
            elif item.endswith(")") and " (" in item:
                item = item.rsplit(" (", 1)[0]
            if item:
                paths.append(item)
        else:
            break
    return paths


def _tool_run_python(args, config):
    """run_python 执行体：隔离子进程跑代码，回传 stdout/stderr。

    子进程 cwd = 专用输出目录：代码里用相对路径写文件即可（如
    open('result.csv','w')），执行后目录里新出现/变化的文件作为
    产物附在结果末尾，UI 渲染成可点击打开的附件卡片。
    """
    code = str(args.get("code") or "").strip()
    if not code:
        return None
    import subprocess
    import sys
    out_dir = run_output_dir()
    before = _snapshot_dir(out_dir)
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-c", code],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL,
            timeout=_PY_TIMEOUT_S, cwd=str(out_dir))
    except subprocess.TimeoutExpired:
        return ("代码执行超过 %d 秒被终止。请简化计算，纯算术改用 "
                "calculator 工具。" % _PY_TIMEOUT_S)
    except OSError as e:
        return "无法启动 Python 子进程（%s）。请改用 calculator。" % e
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    parts = []
    if out:
        parts.append("stdout:\n%s" % out)
    if err:
        parts.append("stderr:\n%s" % err)
    if not parts:
        parts.append("（无输出。注意：想看到结果必须 print()。）")
    text = "\n".join(parts)
    if len(text) > _PY_OUTPUT_CHARS:
        text = text[:_PY_OUTPUT_CHARS] + "\n…（输出过长已截断）"
    if proc.returncode != 0:
        return "【代码执行出错，exit=%d】\n%s" % (proc.returncode, text)
    result = "【代码执行结果】\n%s" % text
    # 产物收集：执行成功才认（失败时可能是半成品文件）
    products = _diff_products(before, _snapshot_dir(out_dir))
    if products:
        lines = ["", "", "【已生成的文件（已作为附件展示给用户）】"]
        for name in products:
            try:
                size = (out_dir / name).stat().st_size
            except OSError:
                size = 0
            lines.append("- %s（%s）" % (out_dir / name, _human_size(size)))
        lines.append("（这些文件用户已经能看到，回答里提一句文件名即可，"
                     "不要把文件内容整段贴进回答；与用户问题无关的文件"
                     "不要主动提。下次执行时中间/临时文件请以 _ 开头"
                     "命名——它们不会展示给用户。）")
        result += "\n".join(lines)
    return result


def _tool_dict_lookup(args, config):
    """dict_lookup 执行体：FreeDictionary API 查英文词。"""
    word = str(args.get("word") or "").strip()
    if not word:
        return None
    if requests is None:
        return "缺少 requests 库，词典查询不可用。请凭已有知识回答。"
    if not re.fullmatch(r"[A-Za-z][A-Za-z'\- ]{0,40}", word):
        return ("词典只支持英文单词或短语。中文词语解释请凭已有知识，"
                "或用 web_search 搜索。")
    try:
        resp = requests.get(
            "https://api.dictionaryapi.dev/api/v2/entries/en/"
            + quote(word), timeout=(5, 10))
    except Exception as e:
        return ("词典查询失败（%s）。可重试一次，或用 web_search 搜"
                "「%s 释义」；都不行再凭已有知识回答。" % (e, word))
    if resp.status_code == 404:
        return "词典里没有查到「%s」，请确认拼写后再试，或用 web_search 搜索。" % word
    if resp.status_code != 200:
        return ("词典查询失败（HTTP %d）。可重试或改用 web_search；"
                "都不行再凭已有知识回答。" % resp.status_code)
    try:
        data = resp.json()
    except ValueError:
        return ("词典返回内容无法解析。可重试或改用 web_search；"
                "都不行再凭已有知识回答。")
    entry = data[0] if isinstance(data, list) and data else None
    if not isinstance(entry, dict):
        return "没有查到「%s」的词条。" % word
    title = str(entry.get("word") or word)
    phonetic = str(entry.get("phonetic") or "").strip()
    if not phonetic:
        for item in entry.get("phonetics") or []:
            text = str(item.get("text") or "").strip()
            if text:
                phonetic = text
                break
    head = "【%s】%s" % (title, phonetic if phonetic.startswith("/")
                         else ("/%s/" % phonetic if phonetic else ""))
    lines = [head]
    for meaning in (entry.get("meanings") or [])[:3]:
        lines.append("%s:" % meaning.get("partOfSpeech", ""))
        for definition in (meaning.get("definitions") or [])[:2]:
            lines.append("  - %s" % definition.get("definition", ""))
            example = str(definition.get("example") or "").strip()
            if example:
                lines.append("    例：%s" % example)
    return "\n".join(lines)


def _wiki_fetch(lang, title):
    """单语言百科摘要；拿不到返回 None（由调用方决定降级）。"""
    url = ("https://%s.wikipedia.org/api/rest_v1/page/summary/%s"
           % (lang, quote(title.strip().replace(" ", "_"))))
    try:
        resp = requests.get(url, timeout=(5, 8), headers={
            "Accept": "application/json",
            "User-Agent": "NailongPet/1.0 (desktop pet chat tool)",
        })
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    extract = str(data.get("extract") or "").strip()
    if not extract:
        return None
    shown = (data.get("titles") or {}).get("normalized") or title
    page = ((data.get("content_urls") or {}).get("desktop") or {}).get("page") or url
    text = "【百科 · %s】\n%s\n（来源：%s）" % (shown, extract, page)
    # 配图直链（原供图优先，缩略图兜底）：提示文案与 read_webpage 共用
    # imgfetch.embed_hint（先 fetch_image 校验再嵌入，2026-12-10 收拢重复）
    img = data.get("originalimage") or data.get("thumbnail") or {}
    img_url = str((img or {}).get("source") or "").strip()
    if img_url.startswith(("http://", "https://")):
        from .imgfetch import embed_hint
        text += embed_hint([img_url])
    return text


def _tool_wiki_summary(args, config):
    """wiki_summary 执行体：中文优先、英文兜底，都失败建议 web_search。"""
    title = str(args.get("title") or "").strip()
    if not title:
        return None
    if requests is None:
        return "缺少 requests 库，百科查询不可用。请凭已有知识回答。"
    lang = str(args.get("lang") or "zh").strip().lower() or "zh"
    if lang not in ("zh", "en"):
        lang = "zh"
    for candidate in ([lang, "en"] if lang != "en" else ["en"]):
        result = _wiki_fetch(candidate, title)
        if result is not None:
            return result
    return ("百科没有找到「%s」（或当前网络访问不了维基百科）。"
            "可换条目标题/英文名再试一次，或改用 web_search 查证；"
            "两条路都试过仍没有，才凭已有知识回答并注明。" % title)


# ---------------------------------------------------------------------------
# 第四梯队：长期记忆（SQLite kv）
# ---------------------------------------------------------------------------

def _memory_db_path():
    """记忆库路径：config_dir/memory.db（和聊天配置同目录）。"""
    from .. import ai_config
    return ai_config._config_dir() / "memory.db"


def _memory_conn():
    path = _memory_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL)")
    return conn


def _tool_remember(args, config):
    """remember 执行体：key=value 存进长期记忆（同 key 覆盖更新）。"""
    key = str(args.get("key") or "").strip()
    value = str(args.get("value") or "").strip()
    if not key or not value:
        return None
    key, value = key[:60], value[:2000]
    try:
        with closing(_memory_conn()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory(key, value, updated) "
                "VALUES(?, ?, ?)",
                (key, value, datetime.now().isoformat(timespec="seconds")))
    except sqlite3.Error as e:
        return "没记住（数据库错误：%s）。请告诉用户记忆功能暂时不可用。" % e
    return ("已记住「%s = %s」。之后用户问起时用 recall 工具查到。"
            % (key, value))


def _tool_recall(args, config):
    """recall 执行体：按 key 精确查 → 模糊查 → 列出全部记忆。"""
    key = str(args.get("key") or "").strip()
    try:
        with closing(_memory_conn()) as conn:
            if key:
                row = conn.execute(
                    "SELECT key, value, updated FROM memory WHERE key = ?",
                    (key,)).fetchone()
                if row is not None:
                    return "【记忆 · %s】%s（记录于 %s）" % row
                fuzzy = conn.execute(
                    "SELECT key, value, updated FROM memory "
                    "WHERE key LIKE ? ORDER BY updated DESC LIMIT 10",
                    ("%" + key + "%",)).fetchall()
                if fuzzy:
                    lines = ["没有正好叫「%s」的记忆，相关的有：" % key]
                    lines += ["- %s = %s（%s）" % r for r in fuzzy]
                    return "\n".join(lines)
                rows = conn.execute(
                    "SELECT key FROM memory ORDER BY updated DESC"
                ).fetchall()
                keys = "、".join(r[0] for r in rows[:20]) or "（还没有任何记忆）"
                return "没有「%s」这条记忆。目前记着的有：%s" % (key, keys)
            rows = conn.execute(
                "SELECT key, value, updated FROM memory "
                "ORDER BY updated DESC LIMIT 20").fetchall()
    except sqlite3.Error as e:
        return "读取记忆失败（%s）。" % e
    if not rows:
        return "还没有长期记忆。可以请用户说「记住……」来创建。"
    return "【长期记忆（最近 %d 条）】\n%s" % (
        len(rows), "\n".join("- %s = %s（%s）" % r for r in rows))


# ---------------------------------------------------------------------------
# 第五梯队（Agent 工作流，2026-12-10，对齐 DeepSeek Harness 的 todo_write）：
# 多步骤任务的持久进度清单。模型整份提交，存 config_dir/todo.json；
# ChatClient 每次组装 system prompt 时用 todo_prompt_hint 把未完成清单
# 注入——上下文被压缩、隔几轮回来接着干都不丢进度（学 harness：计划
# 是持久状态，不是靠模型记忆）。按会话 id 隔离，send_mixin 经
# config["_session_id"] 传入。
# ---------------------------------------------------------------------------

TODO_STATUSES = ("pending", "doing", "done")
_TODO_MARK = {"done": "✅", "doing": "▶", "pending": "⬜"}
_TODO_MAX_ITEMS = 20
_TODO_MAX_SESSIONS = 10


def _todo_store_path():
    """任务清单存储：config_dir/todo.json（{会话id: {items, updated}}）。"""
    from .. import ai_config
    return ai_config._config_dir() / "todo.json"


def _todo_load():
    import json
    try:
        data = json.loads(_todo_store_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _todo_save(store):
    import json
    try:
        _todo_store_path().write_text(
            json.dumps(store, ensure_ascii=False, indent=1),
            encoding="utf-8")
        return True
    except OSError:
        return False


def _todo_render(items):
    lines = []
    for i, it in enumerate(items, 1):
        mark = _TODO_MARK.get(str(it.get("status")), "⬜")
        lines.append("%d. %s %s" % (i, mark, it.get("content") or ""))
    return "\n".join(lines)


def _tool_todo_write(args, config):
    """todo_write 执行体：整份替换本会话的任务清单并持久化。"""
    items = args.get("items")
    if not isinstance(items, list) or not items:
        return None
    cleaned = []
    for it in items[:_TODO_MAX_ITEMS]:
        if not isinstance(it, dict):
            continue
        content = str(it.get("content") or "").strip()[:200]
        status = str(it.get("status") or "pending").strip().lower()
        if not content:
            continue
        if status not in TODO_STATUSES:
            status = "pending"
        cleaned.append({"content": content, "status": status})
    if not cleaned:
        return None
    sid = str((config or {}).get("_session_id") or "default")
    store = _todo_load()
    store[sid] = {"items": cleaned,
                  "updated": datetime.now().isoformat(timespec="seconds")}
    if len(store) > _TODO_MAX_SESSIONS:      # 裁剪到最近更新的 N 个会话
        newest = sorted(store.items(),
                        key=lambda kv: str(kv[1].get("updated") or ""),
                        reverse=True)[:_TODO_MAX_SESSIONS]
        store = dict(newest)
    if not _todo_save(store):
        return "任务清单没保存成功（磁盘错误），本轮请口头汇报进度。"
    done = sum(1 for it in cleaned if it["status"] == "done")
    text = "【任务清单已更新（%d/%d 完成）】\n%s" % (
        done, len(cleaned), _todo_render(cleaned))
    if done == len(cleaned):
        text += "\n（全部完成，可以向用户交付成果了。）"
    else:
        text += ("\n（继续推进：每完成一步就用 todo_write 提交更新过状态"
                 "的整份清单，不要只记在脑子里。）")
    return text


def todo_prompt_hint(config):
    """本会话未完成的任务清单 → system prompt 注入文本；无则返回 ''。"""
    try:
        sid = str((config or {}).get("_session_id") or "")
        if not sid:
            return ""
        entry = _todo_load().get(sid)
        items = (entry or {}).get("items") or []
        if not items or all(str(i.get("status")) == "done" for i in items):
            return ""
        return ("【任务进度】本会话有一份进行中的任务清单（你此前用 "
                "todo_write 建立）：\n%s\n请接着推进未完成项，每完成一步"
                "用 todo_write 提交更新后的整份清单。" % _todo_render(items))
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# 注册表：name → definition/handler/timeout/status/invalid_msg
# 合并进 ai_parts/tools.py 的 TOOLS，payload 组装与分发自动跟随。
# ---------------------------------------------------------------------------

def _local_defs():
    return {
        "search_materials": {
            "type": "function",
            "function": {
                "name": "search_materials",
                "description": (
                    "检索用户自己的课件资料库（如高等数学、计算机导论的"
                    "讲义笔记）。用户问课程内容、概念讲解、作业相关问题时"
                    "先调用它，优先依据资料内容回答，比联网搜索更贴合"
                    "用户的课程。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "检索关键词（从问题里提炼核心词，中英文均可）",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        "get_schedule": {
            "type": "function",
            "function": {
                "name": "get_schedule",
                "description": (
                    "查询用户挂在桌宠里的真实课表。用户问「今天/明天有什么课」"
                    "「我哪天有空」「第几周上什么」时调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": ("查某天：today / tomorrow / "
                                            "后天 / YYYY-MM-DD；缺省查今天"),
                        },
                        "week": {
                            "type": "integer",
                            "description": "查整周课表时给第几周（1 起）；给了 week 就不要给 date",
                        },
                    },
                },
            },
        },
        "get_current_time": {
            "type": "function",
            "function": {
                "name": "get_current_time",
                "description": (
                    "获取当前日期、星期、时间和教学周。涉及「今天/明天/"
                    "现在几点/还有几天」等时间问题、需要推算相对日期时"
                    "先调用它，不要凭感觉猜日期。"
                ),
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "get_weather": {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": (
                    "查询城市天气实况、未来几天概况与逐小时预报。用户问"
                    "天气、要不要带伞穿衣时调用；问「明天/后天/某个日期」"
                    "的天气时把 date 设为对应日期；要「具体到小时/几点"
                    "下雨/早晚多少度」这类分时细节时，把 hourly 设为 true"
                    "（返回每小时温度、体感、降水概率、雨量和风，据此"
                    "可整理成逐小时表格回答）。查不到再考虑 web_search。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "城市名（如「杭州」）；不填用默认城市",
                        },
                        "date": {
                            "type": "string",
                            "description": ("查哪一天：today / tomorrow / "
                                            "后天 / YYYY-MM-DD；不填按今天"),
                        },
                        "hourly": {
                            "type": "boolean",
                            "description": ("true=附带目标日的逐小时明细；"
                                            "用户要分时细节（具体到小时、"
                                            "几点下雨）时才开"),
                        },
                    },
                },
            },
        },
        "calculator": {
            "type": "function",
            "function": {
                "name": "calculator",
                "description": (
                    "精确计算器。任何数字计算（四则、乘方、开方、对数、"
                    "三角函数、阶乘）都必须用它，禁止心算；表达式用 "
                    "Python 语法。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expression": {
                            "type": "string",
                            "description": "算式，如 (3.5+1.2)*2 或 sqrt(2)",
                        },
                    },
                    "required": ["expression"],
                },
            },
        },
        "run_python": {
            "type": "function",
            "function": {
                "name": "run_python",
                "description": (
                    "在隔离的 Python 子进程里执行一段代码并返回输出（含 "
                    "stderr，报错信息会原样回传给你）。适合 calculator "
                    "表达不了的精确计算、日期推算、数据/文本处理、联网取"
                    "数据（requests 已装，务必给 timeout，可作为 web_fetch "
                    "不够用时的通用逃生舱：curl 探链接、解析 JSON、批量"
                    "校验图片直链都行），以及生成文件：代码里把文件写进"
                    "当前工作目录（如 open('result.csv','w')），执行后新"
                    "文件会自动作为附件卡片展示给用户（txt/csv/json/html/"
                    "png 等，依赖库可用时 docx/xlsx 也可以）。⚠️ 只有和"
                    "用户需求直接相关的成品才用普通文件名；中间数据、缓存、"
                    "临时图一律加 _ 前缀（如 _data.json）或用 .tmp 后缀——"
                    "这类文件不会被展示给用户。代码必须 print() 结果；"
                    "不要执行删除等破坏性操作。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "要执行的 Python 代码（单独子进程，无持久状态）",
                        },
                    },
                    "required": ["code"],
                },
            },
        },
        "dict_lookup": {
            "type": "function",
            "function": {
                "name": "dict_lookup",
                "description": (
                    "查英文单词/短语的词典释义、音标和例句。用户问某个"
                    "英文词什么意思、怎么用时调用，比凭记忆背词典可靠。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "word": {
                            "type": "string",
                            "description": "英文单词或短语（如 carry out）",
                        },
                    },
                    "required": ["word"],
                },
            },
        },
        "wiki_summary": {
            "type": "function",
            "function": {
                "name": "wiki_summary",
                "description": (
                    "查人物、地点、作品、概念等条目的百科摘要（中文优先，"
                    "自动回退英文）。需要某个实体的背景介绍时调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "条目标题（如 西湖大学）",
                        },
                        "lang": {
                            "type": "string",
                            "description": "zh 或 en，缺省 zh",
                        },
                    },
                    "required": ["title"],
                },
            },
        },
        "remember": {
            "type": "function",
            "function": {
                "name": "remember",
                "description": (
                    "把一条长期记忆写进桌宠的记事本（跨会话保存）。用户说"
                    "「记住……」「以后提醒我我喜欢……」时调用。key 用简短"
                    "名词（如 咖啡偏好），value 写具体内容。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "key": {
                            "type": "string",
                            "description": "记忆条目名（简短，如 考试安排）",
                        },
                        "value": {
                            "type": "string",
                            "description": "要记住的具体内容",
                        },
                    },
                    "required": ["key", "value"],
                },
            },
        },
        "recall": {
            "type": "function",
            "function": {
                "name": "recall",
                "description": (
                    "读取长期记忆。key 精确或模糊匹配；不给 key 则列出"
                    "最近的全部记忆。回答涉及用户偏好、既定事实时先"
                    "recall 再回答。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "key": {
                            "type": "string",
                            "description": "要查的条目名；缺省列出全部",
                        },
                    },
                },
            },
        },
        # ---- 第五梯队（Agent 工作流）----
        "todo_write": {
            "type": "function",
            "function": {
                "name": "todo_write",
                "description": (
                    "多步骤任务的持久进度清单。需要 3 步以上才能完成的"
                    "任务（找壁纸、做调研、写长报告、多文件生成等）先"
                    "调用它列出子任务（status=pending），推进时整份提交"
                    "更新后的清单（doing/pending/done）。清单持久保存、"
                    "跨轮不丢，是你对抗遗忘的工作台；一步就能答的简单"
                    "问题不要用它。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "items": {
                            "type": "array",
                            "description": "完整任务清单（每次整份替换式提交）",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "content": {
                                        "type": "string",
                                        "description": "子任务一句话描述",
                                    },
                                    "status": {
                                        "type": "string",
                                        "enum": ["pending", "doing", "done"],
                                        "description": "pending 未开始 / doing 进行中 / done 已完成",
                                    },
                                },
                                "required": ["content", "status"],
                            },
                        },
                    },
                    "required": ["items"],
                },
            },
        },
    }


_DEFS = _local_defs()

LOCAL_TOOLS = {
    # ---- 第一梯队 ----
    "search_materials": {
        "definition": _DEFS["search_materials"],
        "handler": _tool_search_materials,
        "timeout_s": 15,
        "status": "正在检索资料库: {query}",
        "invalid_msg": "参数无效：search_materials 需要检索关键词 query。",
        "collect_sources": False,
    },
    "get_schedule": {
        "definition": _DEFS["get_schedule"],
        "handler": _tool_get_schedule,
        "timeout_s": 15,
        "status": "正在查看课表…",
        "invalid_msg": "参数无效：date 用 today/tomorrow/YYYY-MM-DD，week 用整数。",
        "collect_sources": False,
    },
    # ---- 第二梯队 ----
    "get_current_time": {
        "definition": _DEFS["get_current_time"],
        "handler": _tool_get_current_time,
        "timeout_s": 5,
        "status": "正在看时间…",
        "invalid_msg": "参数无效。",
        "collect_sources": False,
    },
    "get_weather": {
        "definition": _DEFS["get_weather"],
        "handler": _tool_get_weather,
        "timeout_s": 25,
        "status": "正在查天气…",
        "invalid_msg": "参数无效：location 给城市名。",
        "collect_sources": False,
    },
    # ---- 第三梯队 ----
    "calculator": {
        "definition": _DEFS["calculator"],
        "handler": _tool_calculator,
        "timeout_s": 5,
        "status": "正在计算: {expression}",
        "invalid_msg": "参数无效：calculator 需要 expression 表达式。",
        "collect_sources": False,
    },
    "run_python": {
        "definition": _DEFS["run_python"],
        "handler": _tool_run_python,
        "timeout_s": 45,    # 子进程 30s 上限 + 联网请求余量
        "status": "正在运行 Python 代码…",
        "invalid_msg": "参数无效：run_python 需要 code 代码。",
        "collect_sources": False,
        "collect_files": True,    # 结果里的【已生成的文件】段收进 output_files
    },
    "dict_lookup": {
        "definition": _DEFS["dict_lookup"],
        "handler": _tool_dict_lookup,
        "timeout_s": 15,
        "status": "正在查词典: {word}",
        "invalid_msg": "参数无效：dict_lookup 需要 word 单词。",
        "collect_sources": False,
    },
    "wiki_summary": {
        "definition": _DEFS["wiki_summary"],
        "handler": _tool_wiki_summary,
        "timeout_s": 20,
        "status": "正在查百科: {title}",
        "invalid_msg": "参数无效：wiki_summary 需要 title 条目名。",
        "collect_sources": False,
    },
    # ---- 第四梯队 ----
    "remember": {
        "definition": _DEFS["remember"],
        "handler": _tool_remember,
        "timeout_s": 5,
        "status": "正在记下: {key}",
        "invalid_msg": "参数无效：remember 需要 key 和 value。",
        "collect_sources": False,
    },
    "recall": {
        "definition": _DEFS["recall"],
        "handler": _tool_recall,
        "timeout_s": 5,
        "status": "正在翻记忆…",
        "invalid_msg": "参数无效。",
        "collect_sources": False,
    },
    # ---- 第五梯队（Agent 工作流）----
    "todo_write": {
        "definition": _DEFS["todo_write"],
        "handler": _tool_todo_write,
        "timeout_s": 5,
        "status": "正在更新任务清单…",
        "invalid_msg": "参数无效：todo_write 需要 items 数组"
                       "（每项含 content 和 status）。",
        "collect_sources": False,
    },
}
