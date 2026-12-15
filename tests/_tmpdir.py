# -*- coding: utf-8 -*-
"""测试用临时目录：每次运行自己独占一份，只删自己建的那一份。

v1.4.6 第三轮修正：以前多个测试脚本用
    BASE = os.path.join(tempfile.gettempdir(), "tc_xxx")
    shutil.rmtree(BASE, ignore_errors=True)
固定目录名 + 无条件 rm -rf。两个测试同时跑会互删数据；万一变量名写错或
被环境改掉，删的就可能不是测试自己的东西。

现在的规矩：
  1. 目录一律用 mkdtemp 建，名字随机、本次独占；
  2. 只删自己登记过的目录（按真实路径逐个比对），绝不按名字猜；
  3. 删不掉就明确报出来（CLEANUP-FAILED），不换更狠的手段、不扩大范围。
"""
import atexit
import os
import shutil
import tempfile

_CREATED = []


def make(prefix):
    """建一个本次进程独占的临时目录，返回绝对路径。"""
    d = tempfile.mkdtemp(prefix=prefix + "_")
    d = os.path.abspath(d)
    _CREATED.append(d)
    return d


def make_in(parent, prefix):
    """在指定父目录下建本次独占子目录。父目录本身永远不会被删。"""
    os.makedirs(parent, exist_ok=True)
    d = os.path.abspath(tempfile.mkdtemp(prefix=prefix + "_", dir=parent))
    _CREATED.append(d)
    return d


def owned(path):
    """这个路径是不是本进程建的（用于拒绝删除外来目录）。"""
    p = os.path.abspath(path)
    return any(p == d or p.startswith(d + os.sep) for d in _CREATED)


def drop(path):
    """删一个本进程建的子目录。不是自己建的一律拒绝，返回 False。"""
    if not owned(path):
        print("CLEANUP-REFUSED not-owned: %s" % path)
        return False
    if not os.path.exists(path):
        return True
    try:
        shutil.rmtree(path)
        return True
    except Exception as exc:
        print("CLEANUP-FAILED %s (%r)" % (path, exc))
        return False


def cleanup_all():
    """删掉本次建的所有目录，失败逐个报出来。返回是否全部成功。"""
    fails = []
    for d in reversed(list(_CREATED)):
        if not os.path.exists(d):
            continue
        try:
            shutil.rmtree(d)
        except Exception as exc:
            fails.append((d, repr(exc)))
    if fails:
        for d, why in fails:
            print("CLEANUP-FAILED %s %s" % (d, why))
        print("CLEANUP: %d 个目录没删掉（不扩大删除范围，请手工处理）" % len(fails))
        return False
    print("CLEANUP-OK %d dirs" % len(_CREATED))
    return True


atexit.register(cleanup_all)