# -*- coding: utf-8 -*-
"""测试用临时目录：每次运行自己独占一份，只删自己建的那一份。

v1.4.6 第三轮修正：以前多个测试脚本用
    BASE = os.path.join(tempfile.gettempdir(), "tc_xxx")
    shutil.rmtree(BASE, ignore_errors=True)
固定目录名 + 无条件 rm -rf。两个测试同时跑会互删数据；万一变量名写错或
被环境改掉，删的就可能不是测试自己的东西。

v1.4.7 修正（测试目录安全边界）：以前 owned() 允许"登记目录的任意子路径"，
    return any(p == d or p.startswith(d + os.sep) for d in _CREATED)
只要调用方传进来的路径落在登记目录下面就算"自己的"。一旦登记目录里被放了
指向外部的符号链接或目录联接，`drop(链接/某文件)` 这种子路径就会被认可，
删除动作顺着链接指到外部数据上。

现在的规矩：
  1. 目录一律用 mkdtemp 建，名字随机、本次独占；
  2. owned() 只认「与登记目录完全相等」的绝对路径，父目录前缀不再算数；
  3. 登记时记下当时的 realpath；现在 realpath 对不上（目录被换成链接/联接）
     就当作不是自己的，拒绝删除；
  4. 删除时永不跟随链接：链接/目录联接只删它本身，绝不进去删内容；
  5. 删不掉就明确报出来（CLEANUP-FAILED），不换更狠的手段、不扩大范围。
"""
import atexit
import os
import tempfile

_CREATED = []        # 登记过的绝对路径（原样，报告用）
_REAL = {}           # normcase(abspath) -> (登记时 realpath, st_dev, st_ino)
_RETAINED = set()    # 明确要求保留（不自动清理）的 key，证据目录用


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _is_link(path):
    """符号链接或 Windows 目录联接都算链接。"""
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True
    isj = getattr(os.path, "isjunction", None)    # Python 3.12+
    if isj is not None:
        try:
            if isj(path):
                return True
        except OSError:
            return True
    return False


def _register(d):
    d = os.path.abspath(d)
    st = os.stat(d)
    _CREATED.append(d)
    _REAL[_key(d)] = (os.path.realpath(d), st.st_dev, st.st_ino)
    return d


def make(prefix):
    """建一个本次进程独占的临时目录，返回绝对路径。"""
    return _register(tempfile.mkdtemp(prefix=prefix + "_"))


def make_in(parent, prefix):
    """在指定父目录下建本次独占子目录。父目录本身永远不会被删。"""
    os.makedirs(parent, exist_ok=True)
    return _register(tempfile.mkdtemp(prefix=prefix + "_", dir=parent))


def retain(path):
    """把本进程建的**那一个**目录从自动清理里摘出来，返回是否摘除成功。

    用途：长跑把统计数据写在调用方指定的持久数据根下时，那份数据是报告的原始证据，
    进程退出不能删。只认登记过且完全相等的路径，子路径/外来路径一律拒绝。
    摘除后 atexit 不再删它，也不会被 cleanup_all() 删掉。
    """
    key = _key(path)
    if key not in _REAL:
        print("RETAIN-REFUSED not-owned: %s" % path)
        return False
    _RETAINED.add(key)
    print("RETAIN-OK %s" % path)
    return True


def is_retained(path):
    return _key(path) in _RETAINED


def owned(path):
    """这个路径是不是本进程建的**那一个**目录（子路径一律不算）。"""
    key = _key(path)
    if key not in _REAL:
        return False
    real, dev, ino = _REAL[key]
    # 完全相等还不够：登记目录本身可能被换成链接/联接指到别处，
    # 或者被删掉后原路径又建了个同名目录。realpath + 文件身份一起核对。
    try:
        now_real = os.path.realpath(path)
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    if _is_link(path):
        return False
    if os.path.normcase(now_real) != os.path.normcase(real):
        return False
    return (st.st_dev, st.st_ino) == (dev, ino)


def _unlink_link(path):
    """只删链接本身，绝不进去。"""
    try:
        os.unlink(path)
        return
    except OSError:
        pass
    os.rmdir(path)      # 目录符号链接 / 目录联接走这条


def _remove_tree(path):
    """删一棵树，但遇到链接/目录联接只删链接本身，不跟进去。"""
    if _is_link(path):
        _unlink_link(path)
        return
    with os.scandir(path) as it:
        entries = list(it)
    for e in entries:
        p = e.path
        if e.is_symlink() or _is_link(p):
            _unlink_link(p)
        elif e.is_dir(follow_symlinks=False):
            _remove_tree(p)
        else:
            os.unlink(p)
    os.rmdir(path)


def drop(path):
    """删一个本进程建的**完整目录**。不是自己建的一律拒绝，返回 False。"""
    if not owned(path):
        print("CLEANUP-REFUSED not-owned: %s" % path)
        return False
    if _is_link(path):
        print("CLEANUP-REFUSED link: %s" % path)
        return False
    if not os.path.exists(path):
        return True
    try:
        _remove_tree(path)
        return True
    except Exception as exc:
        print("CLEANUP-FAILED %s (%r)" % (path, exc))
        return False


def cleanup_all():
    """删掉本次建的所有目录，失败逐个报出来。返回是否全部成功。

    被 retain() 摘出来的目录一律不动（它们是证据，不是垃圾）。
    """
    fails = []
    kept = 0
    for d in reversed(list(_CREATED)):
        if is_retained(d):
            kept += 1
            continue
        if not os.path.exists(d):
            continue
        if not owned(d):
            fails.append((d, "不再是登记时的那个目录（被替换成链接或已移走）"))
            continue
        try:
            _remove_tree(d)
        except Exception as exc:
            fails.append((d, repr(exc)))
    if fails:
        for d, why in fails:
            print("CLEANUP-FAILED %s %s" % (d, why))
        print("CLEANUP: %d 个目录没删掉（不扩大删除范围，请手工处理）" % len(fails))
        return False
    print("CLEANUP-OK %d dirs (retained %d)" % (len(_CREATED) - kept, kept))
    return True


atexit.register(cleanup_all)