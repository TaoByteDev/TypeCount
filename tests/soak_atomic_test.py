# -*- coding: utf-8 -*-
"""_atomic_json（tests/soak_atomic.py）的真实故障测试。

不打桩假装"成功路径"，而是每一步都真的让它失败一次：
  A3 打开/写临时文件失败（临时位置被非空目录占住）
  A4 flush 失败（注入：写进去是真写，flush 才抛）
  A5 fsync 失败（注入 os.fsync）
  A6 replace 失败（注入，平台无关）
  A7 replace 失败（Windows 上真实共享冲突，**平台相关**，见该段说明）
  A8 序列化失败（obj 里塞不可序列化对象）
  A9 打开临时文件失败（注入 _open 抛 PermissionError）
每种失败都必须：返回 False、**原有目标文件一个字节都没变**、临时文件不残留。

平台说明（不要当成通用结论）：
  A7 依赖 Windows 的「文件被占用时 os.replace 失败」这一行为；在允许替换已打开文件的
  平台上它会不成立。所以另设 A6 用注入方式覆盖 replace 失败，A6 与平台无关。

全部使用本次自建临时目录 + 合成数据，不碰真实用户目录。
跑法：python tests/soak_atomic_test.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tmpdir  # noqa: E402
import soak_atomic as sa  # noqa: E402
from soak_atomic import atomic_json  # noqa: E402

TMP = _tmpdir.make("tc_atomic")
FAILED = []
PASSED = [0]


def check(name, cond, extra=""):
    if cond:
        PASSED[0] += 1
    else:
        FAILED.append(name)
        print("FAIL %s  %s" % (name, extra))


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def raw(path):
    with open(path, "rb") as f:
        return f.read()


OLD = {"days": {"2026-12-15": {"keys": 1}}, "note": "旧内容"}
NEW = {"days": {"2026-12-16": {"keys": 2}}, "note": "新内容 中文"}


def fresh(name="t.json", seed=True):
    d = os.path.join(TMP, name.replace(".json", ""))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    if seed:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(OLD, f, ensure_ascii=False)
    return p


def three(name, p, before_bytes, prefix):
    """失败用例统一的三条断言：返回 False / 原文件字节不变 / 无 .tmp 残留。"""
    check(prefix + "-return-false", name is False, str(name))
    check(prefix + "-bytes-intact", raw(p) == before_bytes,
          "原文件被改动了：%r" % raw(p)[:60])
    check(prefix + "-no-tmp-left", not os.path.exists(p + ".tmp"), "残留 " + p + ".tmp")


print("== A1 成功写入 + 读回 ==")
p = fresh()
ok = atomic_json(p, NEW)
check("a1-return-true", ok is True, str(ok))
back = json.loads(read(p))
check("a1-content", back == NEW, str(back))
check("a1-no-tmp-left", not os.path.exists(p + ".tmp"), "残留 " + p + ".tmp")
# 覆盖已有文件时旧值必须完全消失，不能出现新旧混在一起的半截文件
check("a1-overwrite", "旧内容" not in read(p), read(p)[:80])

print("== A2 目录不存在时自动创建 ==")
p = os.path.join(TMP, "deep", "deeper", "x.json")
ok = atomic_json(p, NEW)
check("a2-create-dirs", ok is True and os.path.exists(p), str(ok))
check("a2-content", json.loads(read(p)) == NEW, read(p)[:60])

print("== A3 临时文件写不进去（.tmp 被非空目录占住）==")
p = fresh("t3.json")
os.makedirs(p + ".tmp", exist_ok=True)
with open(os.path.join(p + ".tmp", "junk.bin"), "wb") as f:
    f.write(b"x")
ok = atomic_json(p, NEW)
check("a3-return-false", ok is False, str(ok))
check("a3-target-intact", json.loads(read(p)) == OLD, read(p)[:80])
check("a3-junk-kept", os.path.exists(os.path.join(p + ".tmp", "junk.bin")),
      "清理逻辑把别人的目录删了")
os.remove(os.path.join(p + ".tmp", "junk.bin"))
os.rmdir(p + ".tmp")

print("== A4 flush 失败（独立覆盖，注入在 with 内的 flush）==")
p = fresh("t4.json")
before = raw(p)
_real_open = sa._open


class FlushBoom(object):
    """代理真文件：写是真的写进 .tmp，只有 flush 抛。"""

    def __init__(self, f):
        self._f = f

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._f.close()
        return False

    def write(self, s):
        return self._f.write(s)

    def flush(self):
        raise OSError(28, "模拟 flush 失败（磁盘满）")

    def fileno(self):
        return self._f.fileno()


def _open_flush_boom(*a, **kw):
    return FlushBoom(_real_open(*a, **kw))


sa._open = _open_flush_boom
try:
    ok = atomic_json(p, NEW)
finally:
    sa._open = _real_open
three(ok, p, before, "a4-flush")
check("a4-open-restored", sa._open is _real_open, "注入没恢复，后续测试会被污染")

print("== A5 fsync 失败（独立覆盖）==")
p = fresh("t5.json")
before = raw(p)
real_fsync = os.fsync


def _fsync_boom(fd):
    raise OSError(5, "模拟 fsync 失败")


os.fsync = _fsync_boom
try:
    ok = atomic_json(p, NEW)
finally:
    os.fsync = real_fsync
three(ok, p, before, "a5-fsync")
check("a5-fsync-restored", os.fsync is real_fsync, "注入没恢复")

print("== A6 replace 失败（注入，平台无关）==")
p = fresh("t6.json")
before = raw(p)
real_replace = sa._replace


def _replace_boom(src, dst):
    raise OSError(17, "模拟 os.replace 失败")


sa._replace = _replace_boom
try:
    ok = atomic_json(p, NEW)
finally:
    sa._replace = real_replace
three(ok, p, before, "a6-replace")
check("a6-replace-restored", sa._replace is real_replace, "注入没恢复")

print("== A7 replace 失败（Windows 真实共享冲突，平台相关）==")
p = fresh("t7.json")
before = raw(p)
held = open(p, "r", encoding="utf-8")
try:
    ok = atomic_json(p, NEW)
finally:
    held.close()
three(ok, p, before, "a7-win-share")
if not sys.platform.startswith("win"):
    # 非 Windows 上这条可能不成立，明确说出来，不要当成通用结论
    print("   注意：A7 依赖 Windows 共享冲突行为，本机平台 %s 不属于该范围"
          % sys.platform)

print("== A8 序列化失败（对象不可 JSON 化）==")
p = fresh("t8.json")
before = raw(p)


class Weird(object):
    pass


ok = atomic_json(p, {"bad": Weird()})
three(ok, p, before, "a8-serialize")

print("== A9 打开临时文件就失败（注入 _open）==")
p = fresh("t9.json")
before = raw(p)


def _open_denied(*a, **kw):
    raise PermissionError(13, "模拟没有写权限")


sa._open = _open_denied
try:
    ok = atomic_json(p, NEW)
finally:
    sa._open = _real_open
three(ok, p, before, "a9-open-denied")

print("== A10 空路径 ==")
check("a10-empty-path", atomic_json("", NEW) is False, "空路径居然写成功了")

print("== A11 失败之后还能正常写入（不残留坏状态）==")
p = fresh("t11.json")
atomic_json(p, {"bad": Weird()})
ok = atomic_json(p, NEW)
check("a11-recover", ok is True and json.loads(read(p)) == NEW, read(p)[:80])
check("a11-no-tmp-left", not os.path.exists(p + ".tmp"), "残留 " + p + ".tmp")

print("\n== 汇总 ==")
print("PASS %d / FAIL %d" % (PASSED[0], len(FAILED)))
if FAILED:
    print("失败项：%s" % ", ".join(FAILED))
_tmpdir.cleanup_all()
print("RESULT: %s" % ("ALL EXPECTED" if not FAILED else "FAILED"))
sys.exit(0 if not FAILED else 1)