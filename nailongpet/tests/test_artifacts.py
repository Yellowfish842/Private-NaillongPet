"""运行产物必须落在 NAILONGPET_HOME，不许落在 cwd。

这条是为一个真实缺陷补的：`CanvasClient` 的缓存默认值是相对路径
`canvas_cache.db`，`petlog` 的日志默认写仓库根 `logs/`，于是「在哪个目录
敲命令，产物就落在哪」——在仓库根跑一次测试，工作区就多出未追踪文件。
用 .gitignore 捂住是捂症状，这里直接钉住落点。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

ok = 0


def check(name, cond):
    global ok
    assert cond, "FAIL: " + name
    ok += 1
    print("PASS:", name)


home = tempfile.mkdtemp(prefix="nailongpet-home-")
cwd = tempfile.mkdtemp(prefix="nailongpet-cwd-")
os.environ["NAILONGPET_HOME"] = home
os.environ.pop("NAILONGPET_LOG_DIR", None)
os.chdir(cwd)

from nailongpet import appdirs, petlog                      # noqa: E402

check("app_dir 跟随 NAILONGPET_HOME", str(appdirs.app_dir()) == home)
check("log_dir 落在 app_dir 下", str(petlog.log_dir()) == os.path.join(home, "logs"))

petlog.setup_logging(console=False, force=True)
check("日志文件建在 home 里", os.path.exists(os.path.join(home, "logs", "nailongpet.log")))
petlog.reset()

from nailongpet.canvas.canvas_client import CanvasClient      # noqa: E402

client = CanvasClient("https://example.invalid", "token-placeholder")
check("缓存库建在 home 里", os.path.exists(os.path.join(home, "canvas_cache.db")))
client.close()

off = CanvasClient("https://example.invalid", "token-placeholder", cache_path=None)
check("cache_path=None 仍表示关缓存", off._db is None)
off.close()

check("cwd 里没留下任何产物", os.listdir(cwd) == [])

os.chdir(os.path.dirname(os.path.abspath(__file__)))
print("ARTIFACTS-PASS: %d checks" % ok)
