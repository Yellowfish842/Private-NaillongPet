"""长文档「完整提取 + 缓存 + 按问题检索」链路验证（纯标准库）。"""
import importlib.util
import os
import tempfile
from pathlib import Path

_MOD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "dialogue", "file_extract.py")
spec = importlib.util.spec_from_file_location("file_extract", _MOD)
fe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fe)

ok = 0
fail = []


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
    else:
        fail.append("%s %s" % (name, detail))


# ---------- select_relevant：小文件原样 ----------
small = "[第 1 页]\n很短的一段。"
ex, note = fe.select_relevant(small, "任意问题")
check("小文件原样", ex == small and note == "")

# ---------- 构造 120 页假 PDF 文本，答案在第 90 页 ----------
pages = []
for i in range(1, 121):
    if i == 90:
        pages.append("[第 90 页]\n这里详细讲了 Lebesgue 零测度可积判别法：" +
                     "有界函数可积当且仅当不连续点集是零测集。" * 30)
    else:
        pages.append("[第 %d 页]\n第 %d 页的普通正文内容，"
                     "讲了些常规话题：极限的运算、函数的性质与例题讲解。" % (i, i) * 4)
full = "\n\n".join(pages)
check("全文超预算", len(full) > 10000, "len=%d" % len(full))

ex, note = fe.select_relevant(full, "Lebesgue 零测度可积判别法是什么", budget=10000)
check("检索命中第90页", "零测度可积判别法" in ex, "excerpt=%r…" % ex[:80])
check("检索后不超预算", len(ex) <= 10000, "len=%d" % len(ex))
check("带检索说明", "挑了最相关" in note, note)

# 头部段（目录/开头）应始终在场
check("带头部内容", "[第 1 页]" in ex)

# ---------- 没提问：送前部 ----------
ex2, note2 = fe.select_relevant(full, "", budget=10000)
check("无提问送前部", ex2.startswith("[第 1 页]") and len(ex2) <= 10000)
check("无提问有说明", "未提问" in note2, note2)

# ---------- 无页标的超长文本：按段落硬切后也能命中 ----------
paras = ["段落%d：常规内容描述。" % i * 40 for i in range(1, 401)]
paras[350] = "段落351：关键结论——斯托尔兹-切萨罗定理处理 0/0 型比值极限。" * 20
flat = "\n\n".join(paras)
ex3, note3 = fe.select_relevant(flat, "斯托尔兹-切萨罗定理", budget=8000)
check("无页标也能命中", "斯托尔兹-切萨罗" in ex3, "len=%d" % len(ex3))
check("无页标不超预算", len(ex3) <= 8000, "len=%d" % len(ex3))

# ---------- extract_full_text：完整提取 + 缓存命中 ----------
big_txt = Path(tempfile.mkdtemp()) / "big.txt"
big_txt.write_text("x" * 100000, "utf-8")
t1, n1 = fe.extract_full_text(str(big_txt))
check("完整提取不裁剪", t1 is not None and len(t1) == 100000,
      "len=%s" % (len(t1) if t1 else None))
big_txt.write_text("y" * 50000, "utf-8")   # mtime/size 变 → 缓存失效
t2, n2 = fe.extract_full_text(str(big_txt))
check("文件变化缓存失效", t2 is not None and len(t2) == 50000)

# 同文件第二次读：命中磁盘缓存（手工改写缓存文件验证读的是缓存而非重抽）
t3, n3 = fe.extract_full_text(str(big_txt))
key = fe._cache_key(big_txt)
cache_file = fe._CACHE_DIR / (key + ".txt")
check("缓存文件已写", cache_file.is_file())
cache_file.write_text("cached!" * 10, "utf-8")
t4, n4 = fe.extract_full_text(str(big_txt))
check("命中缓存读缓存", t4 == "cached!" * 10 and n4 == "全文取自缓存", repr(t4[:20]))

# ---------- _split_chunks 段大小受控 ----------
chunks = fe._split_chunks(full)
check("分段不畸长", all(len(c) <= fe.CHUNK_CHARS * 3 for c, _p in chunks),
      "max=%d" % max(len(c) for c, _p in chunks))
check("分段有页号", any(pgs for _c, pgs in chunks))

# ---------- 中英术语桥：中文问题命中英文文档 ----------
en_pages = []
for i in range(1, 121):
    if i == 90:
        en_pages.append("[第 90 页]\n(4) Area of a surface of revolution: "
                        "the lateral surface area of a solid of revolution "
                        "obtained by rotating a curve. " * 10)
    elif i == 60:
        en_pages.append("[第 60 页]\nTaylor's formula with the remainder term "
                        "in Lagrange form. " * 10)
    else:
        en_pages.append("[第 %d 页] Regular text about limits, sets and "
                        "ordinary topics in this chapter. " % i * 8)
en_full = "\n\n".join(en_pages)
ex_b, note_b = fe.select_relevant(en_full, "旋转体的侧面积公式怎么来的",
                                  budget=10000)
check("中文问题命中英文页(旋转体)", "surface of revolution" in ex_b,
      "len=%d" % len(ex_b))
check("检索说明提到术语桥", "术语桥" in note_b, note_b)
ex_b2, _nb = fe.select_relevant(en_full, "泰勒展开的余项是什么形式",
                                budget=10000)
check("中文问题命中英文页(泰勒)", "Taylor" in ex_b2)

# 门控：中文文档不启用术语桥（不产生桥说明）
zh_full = "\n\n".join(
    ("[第 %d 页]\n本页讲解旋转体与侧面积的普通内容。" % i * 30 if i != 90 else
     "[第 90 页]\n侧面积公式的推导：旋转体的侧面展开。" * 30)
    for i in range(1, 121))
ex_zh, note_zh = fe.select_relevant(zh_full, "旋转体的侧面积公式",
                                    budget=10000)
check("中文文档走中文检索", "旋转体" in ex_zh and "术语桥" not in note_zh,
      note_zh)

# ---------- _latin_ratio 门限本身 ----------
check("拉丁占比判断", fe._latin_ratio("abcdef 甲") > 0.5
      and fe._latin_ratio("甲乙丙丁戊己") < 0.5)

print("通过 %d 项，失败 %d 项" % (ok, len(fail)))
for f in fail:
    print("  FAIL:", f)
raise SystemExit(1 if fail else 0)
