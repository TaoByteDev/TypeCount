# -*- coding: utf-8 -*-
"""长跑证据保留（_tmpdir.retain）回归测试。

背景（本次 VM 实测发现）：soak_test.py 用 TYPECOUNT_SOAK_DIR 指定持久数据根时，
只在下面建独占子目录，但仍然把它登记进了 _tmpdir 的 atexit 清理。结果正常退出的
长跑在结束时把 stats.json 一起删掉，final.json 里的 data_dir 指向一个不存在的目录
——报告无法核对原始数据。以前那几份留存的证据是"被 watchdog 打死才侥幸留下"。

这组测试盯两件事：
  1. retain() 的边界（只认自己建的那一个目录，子路径/外来路径拒绝）；
  2. 真实跑一次 soak_test 之后，证据目录还在、内容对得上；不指定数据根时仍然自动清理。

全部用本次自建临时目录 + 合成数据，不碰真实用户统计目录，也不装键盘 Hook
（soak_test 是直接调 on_key 注入计数，不挂低级钩子）。
跑法：python tests/soak_retention_test.py
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, TESTS)
import _tmpdir  # noqa: E402

FAILED = []
PASSED = [0]


def check(name, cond, extra=""):
    if cond:
        PASSED[0] += 1
    else:
        FAILED.append(name)
        print("FAIL %s  %s" % (name, extra))


def case_retain_unit():
    print("== retain() 边界 ==")
    mine = _tmpdir.make("tc_ret_own")
    with open(os.path.join(mine, "keep.txt"), "w", encoding="utf-8") as f:
        f.write("evidence")
    check("retain-owned-true", _tmpdir.retain(mine) is True)
    check("retain-is-retained", _tmpdir.is_retained(mine) is True)
    ok = _tmpdir.cleanup_all()
    check("retain-cleanup-ok", ok is True)
    check("retain-dir-survives", os.path.isdir(mine) and
          os.path.isfile(os.path.join(mine, "keep.txt")))

    # 子路径不是"自己建的那一个目录"，必须拒绝
    sub = os.path.join(mine, "sub")
    os.makedirs(sub, exist_ok=True)
    check("retain-subpath-refused", _tmpdir.retain(sub) is False)
    # 外来路径必须拒绝（不是本进程用 _tmpdir 建的）
    import tempfile
    outside = tempfile.mkdtemp(prefix="tc_ret_out_")
    check("retain-foreign-refused", _tmpdir.retain(outside) is False)
    os.rmdir(outside)
    # 没 retain 的目录仍然要被清掉（别把原语义改坏了）
    normal = _tmpdir.make("tc_ret_normal")
    _tmpdir.cleanup_all()
    check("normal-dir-cleaned", not os.path.exists(normal))

    _tmpdir.drop(mine)


def run_soak(env_base, temp_root, minutes=0.3):
    """跑一次极短 soak，返回 (exit_code, stdout, final_dict)。"""
    env = dict(os.environ)
    env["TYPECOUNT_SOAK_DIR"] = env_base
    env["TEMP"] = temp_root
    env["TMP"] = temp_root
    out_json = os.path.join(temp_root, "final-%d.json" % os.getpid())
    cmd = [sys.executable, os.path.join(TESTS, "soak_test.py"),
           "--minutes", str(minutes), "--kps", "5",
           "--final-json", out_json, "--run-id", "retention-test"]
    p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                       timeout=180)
    final = None
    if os.path.isfile(out_json):
        with open(out_json, "r", encoding="utf-8") as f:
            final = json.load(f)
    return p.returncode, (p.stdout or "") + (p.stderr or ""), final


def case_integration_keep():
    print("== 集成：指定持久数据根，证据必须留下 ==")
    work = _tmpdir.make("tc_ret_int")
    data_root = os.path.join(work, "data")
    os.makedirs(data_root, exist_ok=True)
    rc, out, final = run_soak(data_root, work)
    check("int-final-exists", final is not None, out[-300:])
    if not final:
        return
    dd = final.get("data_dir") or ""
    stats = os.path.join(dd, "stats.json")
    check("int-data-dir-exists", bool(dd) and os.path.isdir(dd), dd)
    check("int-stats-exists", os.path.isfile(stats), stats)
    check("int-rc-is-0-or-2", rc in (0, 2), "rc=%s" % rc)
    if os.path.isfile(stats):
        with open(stats, "r", encoding="utf-8") as f:
            days = json.load(f).get("days", {})
        total = sum((v or {}).get("keys", 0) for v in days.values())
        check("int-stats-keys-positive", total > 0, "total=%s" % total)
        check("int-stats-matches-final", total == final.get("total"),
              "stats=%s final=%s" % (total, final.get("total")))
    # 数据目录必须在调用方给的数据根下面（不能跑去别处）
    check("int-under-data-root",
          os.path.normcase(os.path.abspath(dd)).startswith(
              os.path.normcase(os.path.abspath(data_root))), dd)
    # 日志通道：error.log 必须先建出来（空文件），这样"干净跑零失败"才是可确认的。
    # 以前只在真出错时才建日志，于是干净跑永远只能报"无法确认零失败"。
    check("int-error-log-created", os.path.isfile(os.path.join(dd, "error.log")), dd)
    check("int-log-scan-complete", final.get("log_scan_complete") is True,
          "log_scan_complete=%s" % final.get("log_scan_complete"))
    check("int-save-scan-complete",
          (final.get("save_scan") or {}).get("complete") is True,
          "save_scan=%s" % final.get("save_scan"))
    check("int-no-log-scan-unverified",
          "LOG_SCAN_INCOMPLETE" not in (final.get("unverified_items") or []),
          str(final.get("unverified_items")))

    # 证据目录是子进程建的，本进程不"拥有"它，直接整棵测试目录删掉即可
    _tmpdir.drop(work)


def case_integration_temp_cleanup():
    print("== 集成：不指定数据根，临时目录仍然自动清理 ==")
    work = _tmpdir.make("tc_ret_tmp")
    rc, out, final = run_soak("", work)
    left = []
    for name in os.listdir(work):
        if name.startswith("tc_soak_") and os.path.isdir(os.path.join(work, name)):
            left.append(name)
    check("tmp-no-leftover", not left, str(left[:3]))
    check("tmp-final-dir-gone",
          bool(final) and not os.path.isdir(final.get("data_dir") or ""),
          str(final.get("data_dir") if final else None))
    _tmpdir.drop(work)


if __name__ == "__main__":
    case_retain_unit()
    case_integration_keep()
    case_integration_temp_cleanup()
    print("\nPASS %d / FAIL %d" % (PASSED[0], len(FAILED)))
    if FAILED:
        print("FAILED:", ", ".join(FAILED))
    sys.exit(1 if FAILED else 0)