"""入口模块必须能被导入。

不启动窗口，只验证 `nailongpet.app` / `nailongpet.launch` 能完成模块级导入——
清理死代码时最容易把 `main()` 里的缩进或 import 改坏，而其它 10 个套件
都不导入入口模块，坏掉的入口会显示 10/10 全绿。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ok = 0


def check(name, cond):
    global ok
    assert cond, "FAIL: " + name
    ok += 1
    print("PASS:", name)


import importlib

app = importlib.import_module("nailongpet.app")
check("app 模块可导入", app is not None)
check("app.main 是函数", callable(getattr(app, "main", None)))

launch = importlib.import_module("nailongpet.launch")
check("launch 模块可导入", launch is not None)

# main() 里引用的模块名必须都真实存在（比重跑一遍 start_selftest 便宜）
for name in ("petlog", "colors"):
    check("app 依赖 nailongpet.%s 存在" % name,
          importlib.import_module("nailongpet." + name) is not None)

print("ENTRYPOINT-PASS: %d checks" % ok)
