# -*- coding: utf-8 -*-
"""soak_r2 工具的回归测试（针对独立审查提出的问题）。

这些测试只在临时目录里动手：
 - 不读也不写正在运行的长跑证据目录（D:\\TypeCountSoak\\evidence\\soak-r2）；
 - 不启动 soak_test.py，不碰被测进程；
 - launcher 只跑 -ArchiveOnly / -SelfCheckOnly（SelfCheckOnly 在被测进程已在跑时会按设计失败，
   这里的断言正是"失败原因只能是 stale-soak-test-running，不能是 dataroot/disk"）。

运行：
  python tests/soak_r2/test_harness.py -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
LAUNCHER = os.path.join(HERE, "launcher.ps1")
WATCHDOG = os.path.join(HERE, "watchdog.ps1")
VERIFY = os.path.join(HERE, "verify.py")
PS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                  "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
# 临时工作盘：优先 D（测试盘），退回系统临时目录
SCRATCH_ROOT = r"D:\TypeCountWork\_scratch" if os.path.isdir(r"D:\TypeCountWork") else tempfile.gettempdir()


def run_ps(script, args, timeout=120):
    cmd = [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script] + args
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    return p


def read_text(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


class TestLauncherStatic(unittest.TestCase):
    def setUp(self):
        self.src = read_text(LAUNCHER)

    def test_default_dataroot_not_in_temp(self):
        """问题一：默认 DataRoot 不得落在 Temp，且必须走 dataroot_policy 检查。"""
        self.assertNotIn('Join-Path $env:TEMP "tc_r2"', self.src)
        self.assertIn('if (-not $DataRoot) { $DataRoot = Join-Path (Split-Path -Parent $Repo) "soak-data" }', self.src)
        self.assertIn("dataroot_policy", self.src)
        # 默认值与预检用的同一条正则必须兼容
        import re
        default = os.path.join(os.path.dirname(REPO), "soak-data")
        self.assertIsNone(re.search(r"[\\/](Temp|tmp)([\\/]|$)", default, re.I))
        self.assertIsNotNone(re.search(r"[\\/](Temp|tmp)([\\/]|$)", os.path.join(os.environ.get("TEMP", r"C:\Temp"), "tc_r2"), re.I))

    def test_exit_code_dual_channel(self):
        """问题三相关：必须同时取内核退出码和 observer 退出码并交叉核对。"""
        self.assertIn("GetExitCodeProcess", self.src)
        self.assertIn("exit_code_kernel", self.src)
        self.assertIn("exit_code_observer", self.src)
        self.assertIn("exit_code_consistent", self.src)
        self.assertIn('$_ -like "*$RunId*"', self.src)

    def test_archive_previous_segment(self):
        self.assertIn("Archive-PreviousSegment", self.src)
        self.assertIn('"history"', self.src)

    def test_heartbeat_has_disk(self):
        self.assertIn("disk_free_gb", self.src)


class TestVerify(unittest.TestCase):
    def make_evidence(self, tmp, *, disk_pass=True, waived=False,
                      mapped=0, duration=86400.0, counts=(10, 10, 10),
                      source="kernel", consistent=True, with_exit=True,
                      history=None):
        out = os.path.join(tmp, "evidence")
        os.makedirs(out, exist_ok=True)
        checks = [{"name": "disk_free_gb", "value": 3.75, "pass": disk_pass, "waived": waived},
                  {"name": "dataroot_policy", "value": "D:\\x\\soak-data", "pass": True}]
        with open(os.path.join(out, "precheck.json"), "w", encoding="utf-8") as f:
            json.dump({"run_id": "r-test", "pass": disk_pass or waived, "checks": checks}, f)
        with open(os.path.join(out, "run.csv"), "w", encoding="utf-8") as f:
            f.write("run_id,wall_ts,mono_elapsed_s,private_mb,workingset_mb,cpu_pct,saved_keys,json_kb,alive\n")
            f.write('r-test,2026-12-15T00:00:00,10.0,1,2,0.1,10,1.0,1\n')
        if with_exit:
            with open(os.path.join(out, "exit.json"), "w", encoding="utf-8") as f:
                json.dump({"run_id": "r-test", "duration_s": duration,
                           "exit_code_raw": mapped, "exit_code_mapped": mapped,
                           "exit_code_kernel": mapped, "exit_code_observer": mapped,
                           "exit_code_source": source, "exit_code_consistent": consistent}, f)
        s, sv, t = counts
        with open(os.path.join(out, "final.json"), "w", encoding="utf-8") as f:
            json.dump({"run_id": "r-test", "sent": s, "saved": sv, "total": t}, f)
        if history:
            for rid, hd in history.items():
                d = os.path.join(out, "history", rid)
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "exit.json"), "w", encoding="utf-8") as f:
                    json.dump({"run_id": rid, "duration_s": hd[0], "exit_code_mapped": hd[1],
                               "exit_code_kernel": hd[1], "exit_code_observer": hd[1],
                               "exit_code_source": "kernel", "exit_code_consistent": True}, f)
                with open(os.path.join(d, "final.json"), "w", encoding="utf-8") as f:
                    json.dump({"run_id": rid, "sent": 5, "saved": 5, "total": 5}, f)
                with open(os.path.join(d, "run.csv"), "w", encoding="utf-8") as f:
                    f.write("run_id,wall_ts,mono_elapsed_s,private_mb,workingset_mb,cpu_pct,saved_keys,json_kb,alive\n")
        return out

    def run_verify(self, out, *extra):
        cmd = [sys.executable, VERIFY, "--out", out] + list(extra)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(os.path.join(out, "verify.json"), encoding="utf-8") as f:
            rep = json.loads(f.read())
        return p.returncode, rep

    def test_good_run_passes(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "PASS", rep)
            self.assertEqual(rc, 0)

    def test_waived_disk_is_fail(self):
        """问题二：waived 不得当通过。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, disk_pass=False, waived=True)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertNotEqual(rc, 0)
            self.assertTrue(any("waived" in n for n in rep["notes"]), rep["notes"])

    def test_missing_exit_is_fail(self):
        """问题三：没有退出码不能 PASS。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, with_exit=False)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_bad_exit_code_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, mapped=11)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_fallback_exit_code_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, source="fallback", consistent=False)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_restarted_run_is_conditional(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=43200.0, counts=(5, 5, 5),
                                     history={"r-old": (43200.0, 0)})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "CONDITIONAL", rep)
            self.assertNotEqual(rc, 0)


class TestLauncherRuntime(unittest.TestCase):
    def test_archive_only_moves_previous_segment(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = os.path.join(tmp, "evidence")
            os.makedirs(out)
            with open(os.path.join(out, "run.json"), "w", encoding="utf-8") as f:
                json.dump({"run_id": "r-old-1"}, f)
            with open(os.path.join(out, "exit.json"), "w", encoding="utf-8") as f:
                json.dump({"run_id": "r-old-1", "exit_code_mapped": 0}, f)
            with open(os.path.join(out, "run.csv"), "w", encoding="utf-8") as f:
                f.write("run_id,wall_ts\nr-old-1,x\n")
            p = run_ps(LAUNCHER, ["-RunIdBase", "r-test", "-OutRoot", out, "-ArchiveOnly"])
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            dest = os.path.join(out, "history", "r-old-1")
            self.assertTrue(os.path.exists(os.path.join(dest, "exit.json")))
            self.assertTrue(os.path.exists(os.path.join(dest, "run.csv")))
            self.assertFalse(os.path.exists(os.path.join(out, "exit.json")))

    def test_selfcheck_dataroot_policy_passes(self):
        """默认 DataRoot 必须能过 dataroot_policy；唯一允许的失败项是 stale-soak（真长跑在跑时）。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = os.path.join(tmp, "evidence")
            p = run_ps(LAUNCHER, ["-RunIdBase", "r-test", "-OutRoot", out, "-SelfCheckOnly"])
            pre_path = os.path.join(out, "precheck.json")
            self.assertTrue(os.path.exists(pre_path), p.stdout + p.stderr)
            pre = json.loads(read_text(pre_path))
            checks = {c["name"]: c for c in pre["checks"]}
            self.assertTrue(checks["dataroot_policy"]["pass"], checks["dataroot_policy"])
            self.assertTrue(checks["datadir_under_root"]["pass"], checks["datadir_under_root"])
            fails = pre.get("failures") or []
            self.assertFalse(any("dataroot" in f for f in fails), fails)
            self.assertFalse(any("disk_free" in f for f in fails), fails)
            if fails:
                self.assertEqual(fails, ["stale-soak-test-running"], fails)
                self.assertEqual(p.returncode, 15)


class TestWatchdogDryRun(unittest.TestCase):
    def setup_evidence(self, tmp, hb, exit_obj=None, run_obj=None):
        out = os.path.join(tmp, "evidence")
        os.makedirs(out)
        if hb is not None:
            with open(os.path.join(out, "launcher.heartbeat"), "w", encoding="utf-8") as f:
                json.dump(hb, f)
        if exit_obj is not None:
            with open(os.path.join(out, "exit.json"), "w", encoding="utf-8") as f:
                json.dump(exit_obj, f)
        if run_obj is not None:
            with open(os.path.join(out, "run.json"), "w", encoding="utf-8") as f:
                json.dump(run_obj, f)
        return out

    def last_event(self, out):
        path = os.path.join(out, "watchdog-events.jsonl")
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = [json.loads(x) for x in f if x.strip()]
        return lines[-1]

    def test_stop_flag_skips(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.setup_evidence(tmp, hb=None)
            open(os.path.join(out, "stop.flag"), "w").close()
            p = run_ps(WATCHDOG, ["-OutRoot", out, "-DryRun"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(self.last_event(out)["reason"], "human-stop")

    def test_clean_exit_skips(self):
        now = int(datetime.now(timezone.utc).timestamp())
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.setup_evidence(
                tmp,
                hb={"ts": "x", "epoch": now, "pid": 999999, "stage": "finished", "run_id": "r1"},
                exit_obj={"run_id": "r1", "exit_code_mapped": 0})
            p = run_ps(WATCHDOG, ["-OutRoot", out, "-DryRun"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(self.last_event(out)["reason"], "heartbeat-finished")

    def test_old_exit_json_not_treated_as_clean(self):
        """旧段落的 exit.json 不能把新一段判成已正常结束。"""
        old = int(datetime.now(timezone.utc).timestamp()) - 7200
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.setup_evidence(
                tmp,
                hb={"ts": "x", "epoch": old, "pid": 999999, "stage": "running", "run_id": "r-new"},
                exit_obj={"run_id": "r-old", "exit_code_mapped": 0},
                run_obj={"run_id": "r-new"})
            p = run_ps(WATCHDOG, ["-OutRoot", out, "-DryRun"])
            self.assertEqual(p.returncode, 0, p.stderr)
            ev = self.last_event(out)
            self.assertNotEqual(ev["reason"], "clean-exit", ev)
            self.assertEqual(ev["run_id"], "r-new")
            # DryRun 不得写重启计数、不得重启
            self.assertFalse(os.path.exists(os.path.join(out, "restarts.json")))

    def test_watchdog_knows_both_hosts(self):
        src = read_text(WATCHDOG)
        self.assertIn("powershell.exe", src)
        self.assertIn("pwsh.exe", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)