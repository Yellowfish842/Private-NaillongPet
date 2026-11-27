"""生成课表示例文件：data/samples/timetable.sample.{docx,xlsx,pdf}。

用途有两个：
1. 让人手里有个能直接拿来试「AI 识别」的文件；
2. 自检脚本拿它当输入，确认三种格式都能抽出文字。

这些示例是"像真课表"的：Word 里是一张 节次 × 星期 的表，Excel 里是
一张网格表 + 一张课程清单（还带一个日期单元格，用来验证日期序列号换算），
PDF 里是同样内容的文本版。

跑法：python tools\\make_samples.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "samples"

TERM_NAME = "2026 秋季学期"
TERM_START = "2026-09-07"
WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五"]
# 这套作息故意和程序内置的不一样（上午 08:20 开始、晚上到 22:30），
# 用来演示"从文件里自动匹配课节时间"。
PERIOD_TIMES = [
    ("08:20", "09:05"), ("09:15", "10:00"),
    ("10:20", "11:05"), ("11:15", "12:00"),
    ("14:00", "14:45"), ("14:55", "15:40"),
    ("16:00", "16:45"), ("16:55", "17:40"),
    ("19:00", "19:45"), ("19:55", "20:40"),
    ("20:50", "21:35"), ("21:45", "22:30"),
]


def _block(start: int, end: int) -> tuple[str, str]:
    """第 start-end 节合成一行，用于课表网格。"""
    return ("{0}-{1} 节".format(start, end),
            "{0}-{1}".format(PERIOD_TIMES[start - 1][0], PERIOD_TIMES[end - 1][1]))


PERIODS = [_block(1, 2), _block(3, 4), _block(5, 6), _block(7, 8)]

# 行 = 节次，列 = 星期
GRID = [
    ["高等数学\n王建国 A201", "大学英语\n李梅 B305", "", "线性代数\n张伟 A102", ""],
    ["", "数据结构\n陈静 C204", "高等数学\n王建国 A201", "", "体育\n赵强 操场"],
    ["大学物理\n刘洋 D401", "", "程序设计\n孙丽 C301", "大学英语\n李梅 B305", ""],
    ["程序设计\n孙丽 C301", "", "", "形势与政策\n周敏 E102", "线性代数\n张伟 A102"],
]

COURSES = [
    ("高等数学", "MATH101", "王建国", 5.0, "1-16 周"),
    ("大学英语", "ENG102", "李梅", 3.0, "1-16 周"),
    ("线性代数", "MATH102", "张伟", 3.0, "1-8 周"),
    ("数据结构", "CS201", "陈静", 4.0, "2-16 周"),
    ("大学物理", "PHY101", "刘洋", 4.0, "1-16 周"),
    ("程序设计", "CS101", "孙丽", 4.0, "1-16 周"),
    ("体育", "PE101", "赵强", 1.0, "1-16 周"),
    ("形势与政策", "POL101", "周敏", 1.0, "9-16 周"),
]


def cell_text(value: str) -> str:
    return value.replace("\n", " ")


# ----------------------------------------------------------------------
# Word
# ----------------------------------------------------------------------

def make_docx(target: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("2026 秋季学期 课程表")
    run.bold = True

    doc.add_paragraph("{0} 开学，共 18 周（第 1-16 周上课，第 17-18 周考试）".format(TERM_START))

    table = doc.add_table(rows=1, cols=len(WEEKDAYS) + 1)
    table.style = "Table Grid"
    header = table.rows[0].cells
    header[0].text = "节次 / 星期"
    for index, day in enumerate(WEEKDAYS, start=1):
        header[index].text = day

    for index, period in enumerate(PERIODS):
        row = table.add_row().cells
        row[0].text = "{0}\n({1})".format(period[0], period[1])
        for column in range(len(WEEKDAYS)):
            row[column + 1].text = cell_text(GRID[index][column])

    doc.add_paragraph("")
    doc.add_paragraph("作息时间（第几节从几点到几点）：")
    clock = doc.add_table(rows=1, cols=2)
    clock.style = "Table Grid"
    clock.rows[0].cells[0].text = "节次"
    clock.rows[0].cells[1].text = "时间"
    for index, (start, end) in enumerate(PERIOD_TIMES, start=1):
        cells = clock.add_row().cells
        cells[0].text = "第 {0} 节".format(index)
        cells[1].text = "{0}-{1}".format(start, end)

    doc.add_paragraph("备注：9 月 14 日（第 2 周）因军训停课一次；国庆假期 10 月 1-7 日不上课。")
    doc.save(str(target))


# ----------------------------------------------------------------------
# Excel
# ----------------------------------------------------------------------

CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

WORKBOOK = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="课表" sheetId="1" r:id="rId1"/>
<sheet name="课程信息" sheetId="2" r:id="rId2"/>
<sheet name="作息" sheetId="3" r:id="rId3"/>
</sheets>
</workbook>"""

WORKBOOK_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>
<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>
<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>
<cellXfs count="2">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
</cellXfs>
</styleSheet>"""


def _sheet(rows_xml: str, dimension: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<dimension ref=\"{0}\"/><sheetData>{1}</sheetData></worksheet>"
    ).format(dimension, rows_xml)


def _sheet1_xml(strings: dict[str, int]) -> str:
    """课表网格：第 1 行表头，第 2 行起每个节次一行。"""

    def cell(ref: str, text: str) -> str:
        if not text:
            return ""
        return '<c r="{0}" t="s"><v>{1}</v></c>'.format(ref, strings[text])

    rows = []
    header = ["节次"] + WEEKDAYS
    for col, text in zip("ABCDEF", header):
        rows.append((1, col, text))
    for row_index, period in enumerate(PERIODS, start=2):
        rows.append((row_index, "A", period[0]))
        for col_index, day in enumerate(WEEKDAYS):
            rows.append((row_index, "BCDEF"[col_index], cell_text(GRID[row_index - 2][col_index])))
    by_row: dict[int, list[str]] = {}
    for row_index, col, text in rows:
        by_row.setdefault(row_index, []).append(cell("{0}{1}".format(col, row_index), text))
    xml = "".join(
        '<row r="{0}">{1}</row>'.format(index, "".join(cells))
        for index, cells in sorted(by_row.items())
    )
    return _sheet(xml, "A1:F5")


def _sheet2_xml(strings: dict[str, int]) -> str:
    """课程清单：课程名称 / 代码 / 教师 / 学分 / 周次，外加一个日期单元格。"""
    header = ["课程名称", "课程代码", "任课教师", "学分", "上课周次"]
    rows = []
    for col, text in zip("ABCDE", header):
        rows.append('<c r="{0}1" t="s"><v>{1}</v></c>'.format(col, strings[text]))
    top = '<row r="1">{0}</row>'.format("".join(rows))

    body = []
    for index, (name, code, teacher, credit, weeks) in enumerate(COURSES, start=2):
        body.append(
            '<row r="{0}">'
            '<c r="A{0}" t="s"><v>{1}</v></c>'
            '<c r="B{0}" t="s"><v>{2}</v></c>'
            '<c r="C{0}" t="s"><v>{3}</v></c>'
            '<c r="D{0}"><v>{4}</v></c>'
            '<c r="E{0}" t="s"><v>{5}</v></c>'
            "</row>".format(index, strings[name], strings[code], strings[teacher], credit, strings[weeks])
        )
    body.append(
        '<row r="10"><c r="A10" t="s"><v>{0}</v></c><c r="B10" s="1"><v>46272</v></c></row>'.format(
            strings["开学日期"])
    )
    return _sheet(top + "".join(body), "A1:E10")


def _sheet3_xml(strings: dict[str, int]) -> str:
    """作息表：节次 / 开始 / 结束，一行一节。"""
    rows = ['<row r="1">' + "".join(
        '<c r="{0}1" t="s"><v>{1}</v></c>'.format(col, strings[text])
        for col, text in zip("ABC", ("节次", "开始", "结束"))
    ) + "</row>"]
    for index, (start, end) in enumerate(PERIOD_TIMES, start=2):
        rows.append(
            '<row r="{0}">'
            '<c r="A{0}"><v>{1}</v></c>'
            '<c r="B{0}" t="s"><v>{2}</v></c>'
            '<c r="C{0}" t="s"><v>{3}</v></c>'
            "</row>".format(index, index - 1, strings[start], strings[end])
        )
    return _sheet("".join(rows), "A1:C13")


def make_xlsx(target: Path) -> None:
    strings: dict[str, int] = {}

    def intern(text: str) -> None:
        if text and text not in strings:
            strings[text] = len(strings)

    intern("节次")
    for day in WEEKDAYS:
        intern(day)
    for period in PERIODS:
        intern(period[0])
    for row in GRID:
        for cell in row:
            intern(cell_text(cell))
    for item in COURSES:
        for value in item:
            intern(str(value))
    for extra in ("课程名称", "课程代码", "任课教师", "学分", "上课周次", "开学日期",
                  "开始", "结束"):
        intern(extra)
    for start, end in PERIOD_TIMES:
        intern(start)
        intern(end)

    shared = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{0}" uniqueCount="{0}">'
        + "".join("<si><t>{0}</t></si>".format(_escape(text)) for text in strings)
        + "</sst>"
    ).format(len(strings))

    with ZipFile(target, "w", ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CT)
        zf.writestr("_rels/.rels", ROOT_RELS)
        zf.writestr("xl/workbook.xml", WORKBOOK)
        zf.writestr("xl/_rels/workbook.xml.rels", WORKBOOK_RELS)
        zf.writestr("xl/styles.xml", STYLES)
        zf.writestr("xl/sharedStrings.xml", shared)
        zf.writestr("xl/worksheets/sheet1.xml", _sheet1_xml(strings))
        zf.writestr("xl/worksheets/sheet2.xml", _sheet2_xml(strings))
        zf.writestr("xl/worksheets/sheet3.xml", _sheet3_xml(strings))


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# ----------------------------------------------------------------------
# PDF（手写一个最小可读 PDF：Helvetica + 未压缩内容流）
# ----------------------------------------------------------------------

def _pdf_escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def make_pdf(target: Path) -> None:
    block_of = {start: PERIODS[(start - 1) // 2][1] for start in (1, 3, 5, 7)}
    blocks = block_of
    lines = [
        "2026 Fall Timetable (demo file for AI import)",
        "Term start: {0}, 18 weeks".format(TERM_START),
        "",
        "WE1 {0} MATH101 Advanced Mathematics   Wang Jianguo  A201".format(blocks[1]),
        "WE1 {0} ENG102   College English        Li Mei       B305".format(blocks[3]),
        "WE2 {0} CS201    Data Structures       Chen Jing    C204".format(blocks[5]),
        "WE3 {0} MATH101  Advanced Mathematics  Wang Jianguo  A201".format(blocks[1]),
        "WE4 {0} POL101   Current Affairs       Zhou Min     E102".format(blocks[7]),
        "WE5 {0} MATH102  Linear Algebra        Zhang Wei    A102".format(blocks[1]),
        "",
        "Periods (bell schedule):",
    ]
    # 一行一节，靠 "1 08:20-09:05" 这种写法让程序能直接匹配作息
    lines.extend("{0} {1}-{2}".format(index, start, end)
                 for index, (start, end) in enumerate(PERIOD_TIMES, start=1))
    lines.extend(["", "Notes: week 2 Monday cancelled (military training)."])
    content = ["BT", "/F1 11 Tf", "40 780 Td", "14 TL"]
    for line in lines:
        content.append("({0}) Tj T*".format(_pdf_escape(line)))
    content.append("ET")
    stream = "\n".join(content).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += "{0} 0 obj\n".format(index).encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += "xref\n0 {0}\n".format(len(objects) + 1).encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += "{0:010d} 00000 n \n".format(offset).encode()
    out += "trailer\n<< /Size {0} /Root 1 0 R >>\nstartxref\n{1}\n%%EOF\n".format(
        len(objects) + 1, xref_at).encode()
    target.write_bytes(bytes(out))


# ----------------------------------------------------------------------

def main() -> int:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    made = []
    for name, func in (("timetable.sample.docx", make_docx),
                       ("timetable.sample.xlsx", make_xlsx),
                       ("timetable.sample.pdf", make_pdf)):
        target = SAMPLES / name
        func(target)
        made.append((name, target.stat().st_size))
    for name, size in made:
        print("写出 {0}（{1:.1f} KB）".format(name, size / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
