# -*- coding: utf-8 -*-
"""_atomic_json（tests/soak_atomic.py）的真实故障测试。

不打桩模拟"成功路径"，而是每一步都真的让它失败一次：
  - 建目录 / 打开临时文件失败
  - flush / fsync 失败
  - os.replace 失败（目标被占用，Windows 上真实会发生）
  - 序列化失败（obj 里塞不可序列化对象）
每种失败都必须：返回 False、**原有目标文件一个字节都没变**、临时文件不残留。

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

print("== A4 flush / fsync 失败 ==")
p = fresh("t4.json")
real_fsync = os.fsync


def boom(fd):
    raise OSError(5, "模拟 fsync 失败")


os.fsync = boom
try:
    ok = atomic_json(p, NEW)
finally:
    os.fsync = real_fsync
check("a4-return-false", ok is False, str(ok))
check("a4-target-intact", json.loads(read(p)) == OLD, read(p)[:80])
check("a4-no-tmp-left", not os.path.exists(p + ".tmp"), "失败后临时文件残留")

print("== A5 os.replace 失败（目标被占用，真实共享冲突）==")
p = fresh("t5.json")
held = open(p, "r", encoding="utf-8")
try:
    ok = atomic_json(p, NEW)
finally:
    held.close()
check("a5-return-false", ok is False, str(ok))
check("a5-target-intact", json.loads(read(p)) == OLD, read(p)[:80])
check("a5-no-tmp-left", not os.path.exists(p + ".tmp"), "失败后临时文件残留")

print("== A6 序列化失败（对象不可 JSON 化）==")
p = fresh("t6.json")


class Weird(object):
    pass


ok = atomic_json(p, {"bad": Weird()})
check("a6-return-false", ok is False, str(ok))
check("a6-target-intact", json.loads(read(p)) == OLD, read(p)[:80])
check("a6-no-tmp-left", not os.path.exists(p + ".tmp"), "失败后临时文件残留")

print("== A7 空路径 ==")
check("a7-empty-path", atomic_json("", NEW) is False, "空路径居然写成功了")

print("== A8 失败之后还能正常写入（不残留坏状态）==")
p = fresh("t8.json")
atomic_json(p, {"bad": Weird()})
ok = atomic_json(p, NEW)
check("a8-recover", ok is True and json.loads(read(p)) == NEW, read(p)[:80])

print("\n== 汇总 ==")
print("PASS %d / FAIL %d" % (PASSED[0], len(FAILED)))
if FAILED:
    print("失败项：%s" % ", ".join(FAILED))
_tmpdir.cleanup_all()
print("RESULT: %s" % ("ALL EXPECTED" if not FAILED else "FAILED"))
sys.exit(0 if not FAILED else 1)