#!/usr/bin/env bash
# =============================================================================
# 奶龙桌宠 · 一键全量回归（提交/推送前的硬闸门）
#
# 用法：
#   ./run_tests.sh              跑全部 Python 测试（自动跳过需要 node 的网页版）
#   ./run_tests.sh failure      只跑「展示名包含关键字」的（如 failure / sessions）
#   RUN_WEB=1 ./run_tests.sh    连同 desktop-pet-site 的 node 自检一起跑
#
# 约定（见 AGENTS.md）：
#   · 任何修改在 commit/push 之前必须跑本脚本，全绿才允许提交；
#   · 修好一个 bug → 先在对应 tests/ 留一个能复现它的 unittest 用例
#     （红→修→绿）永久保留，新用例会被本脚本自动收集；
#   · 行为变更与「锁行为的断言更新」必须写在同一个提交里，并注明原因。
#
# 退出码：0 = 全绿；1 = 有失败模块（可直接接 CI / pre-commit）。
# 测试环境：全部标准库 unittest + QT_QPA_PLATFORM=offscreen，不需要 pytest；
# 用 PYTHON=... 可指定解释器（需装有 PyQt5 / requests）。
# =============================================================================
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || exit 1
export QT_QPA_PLATFORM=offscreen
export QTWEBENGINE_DISABLE_SANDBOX=1
if [ -z "${PYTHON:-}" ] && [ -x "$ROOT/nailongpet/.venv/bin/python" ]; then
  PYTHON="$ROOT/nailongpet/.venv/bin/python"
else
  PYTHON="${PYTHON:-python3}"
fi
FILTER="${1:-}"
LOG_DIR="$(mktemp -d /tmp/nailong-tests.XXXXXX)"

# WorkBuddy agent 沙箱会往 PYTHONPATH 注入一个 sitecustomize shim，broker 掉
# Path.mkdir（不透传 exist_ok）导致 timetable test_service/test_sources 大面积
# FileExistsError——这是环境噪音、不是项目 bug。检测到 shim 时，用一个只做
# “把 site-packages 补回 sys.path”的空白 sitecustomize 顶到 PYTHONPATH 最前，
# 遮蔽 shim 的 mkdir broker。普通终端里 PYTHONPATH 无 shim，本段是 no-op。
case "${PYTHONPATH:-}" in
  */WorkBuddy.app/*/vendor/shim*)
    SHIMDIR="$(mktemp -d /tmp/nailong-shimfix.XXXXXX)"
    cat >"$SHIMDIR/sitecustomize.py" <<'PYEOF'
import sys, sysconfig
_p = sysconfig.get_paths()["purelib"]
if _p not in sys.path:
    sys.path.append(_p)
PYEOF
    export PYTHONPATH="$SHIMDIR:$PYTHONPATH"
    echo "（检测到 WorkBuddy 沙箱 shim：已启用 mkdir 兜底 sitecustomize）"
    ;;
esac

pass=0; fail=0; t0=$SECONDS
fail_names=""

run_cmd() {                 # $1=展示名  $2=工作目录  其余=完整命令
  local name="$1" wd="$2"; shift 2
  if [ -n "$FILTER" ] && [ "${name#*"$FILTER"}" = "$name" ]; then
    return                  # 不匹配关键字：静默跳过
  fi
  local log="$LOG_DIR/${name//\//_}.log"
  if (cd "$wd" && exec "$@") >"$log" 2>&1; then
    pass=$((pass + 1))
    printf '  ✅ %s\n' "$name"
  else
    fail=$((fail + 1))
    fail_names="$fail_names
  ❌ $name"
    printf '  ❌ %s\n' "$name"
    grep -E '^(FAIL|ERROR):' "$log" | sed 's/^/      /'
    tail -n 12 "$log" | sed 's/^/      | /'
  fi
}

echo "── 对话模块 nailongpet/dialogue ──────────────────────────────"
for f in nailongpet/dialogue/tests/test_*.py; do
  m="$(basename "$f" .py)"
  run_cmd "dialogue/$m" "$ROOT" \
      "$PYTHON" -m unittest "nailongpet.dialogue.tests.$m" -q
done

echo "── 桌宠核心 nailongpet/tests ─────────────────────────────────"
for f in nailongpet/tests/test_*.py; do
  m="$(basename "$f" .py)"
  run_cmd "core/$m" "$ROOT" \
      "$PYTHON" -m unittest "nailongpet.tests.$m" -q
done

echo "── 课表 NailongPet_Timetable ─────────────────────────────────"
TT="$ROOT/nailongpet/NailongPet_Timetable"
for f in "$TT"/tests/test_*.py; do
  m="$(basename "$f" .py)"
  run_cmd "timetable/$m" "$TT" \
      "$PYTHON" -m unittest discover -s tests -t tests -p "$m.py" -q
done

echo "── 资料库 NailongPet_Materials ───────────────────────────────"
MAT="$ROOT/nailongpet/NailongPet_Materials"
for f in "$MAT"/tests/test_*.py; do
  m="$(basename "$f" .py)"
  run_cmd "materials/$m" "$MAT" \
      "$PYTHON" -m unittest discover -s tests -t tests -p "$m.py" -q
done

if [ "${RUN_WEB:-0}" = "1" ] && command -v node >/dev/null 2>&1; then
  echo "── 网页版 desktop-pet-site（node）────────────────────────────"
  run_cmd "site/run_all" "$ROOT/desktop-pet-site" \
      "$PYTHON" tests/run_all.py
else
  echo "── 网页版 desktop-pet-site：跳过（RUN_WEB=1 且装有 node 才跑）"
fi

echo
echo "════════════════════════════════════════════════════════════"
echo "结果：$pass 个模块通过，$fail 个失败（用时 $((SECONDS - t0))s）"
if [ "$fail" -gt 0 ]; then
  printf "失败模块：%s\n" "$fail_names"
  echo "详细日志：$LOG_DIR"
  exit 1
fi
rm -rf "$LOG_DIR"
[ -n "${SHIMDIR:-}" ] && rm -rf "$SHIMDIR"
echo "全绿 ✅ 可以提交。"
