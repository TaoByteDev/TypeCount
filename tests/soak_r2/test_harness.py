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
        # R4.3：进程退出后 $proc.Handle 会变 null，句柄必须当场抓
        self.assertLess(self.src.index("$procHandle = $proc.Handle"),
                        self.src.index("$proc.WaitForExit()"),
                        "句柄必须在 WaitForExit 之前抓")
        # 单通道不能自证一致，且必须把通道数写进 exit.json
        self.assertIn("if ($channels -lt 2)", self.src)
        self.assertIn("exit_code_channels = $channels", self.src)

    def test_exit_code_unsigned_normalized(self):
        """被强杀时退出码是 4294967295（DWORD），直接 [int] 会抛异常并把两个通道一起打掉。

        实测：3 分钟分段被 Stop-Process -Force 杀掉后，kernel 和 observer 都变 null，
        exit.json 退化成 fallback=1 / channels=0 / consistent=false——看起来像"拿不到退出码"，
        其实是被 32 位转换炸掉的。两个通道必须走同一个有符号归一化函数。
        """
        self.assertIn("function ConvertTo-TcSignedCode", self.src)
        self.assertIn("ConvertTo-TcSignedCode $codeBox", self.src)
        self.assertIn("ConvertTo-TcSignedCode ([int64]", self.src)
        # 不允许再出现裸的 Int32 强转
        self.assertNotIn("[int]$codeBox", self.src)
        self.assertNotIn("$obsCode = [int](", self.src)

    def test_archive_previous_segment(self):
        self.assertIn("Archive-PreviousSegment", self.src)
        self.assertIn('"history"', self.src)

    def test_heartbeat_has_disk(self):
        self.assertIn("disk_free_gb", self.src)

    def test_launcher_records_campaign(self):
        """批次标识必须落进 precheck/run/exit/心跳，供 verify 分组。"""
        self.assertIn("$CampaignId", self.src)
        for key in ("campaign_id = $CampaignId",):
            self.assertIn(key, self.src)
        self.assertGreaterEqual(self.src.count("campaign_id = $CampaignId"), 4)


class TestVerify(unittest.TestCase):
    def make_evidence(self, tmp, *, disk_pass=True, waived=False,
                      mapped=0, duration=86400.0, counts=(10, 10, 10),
                      source="kernel", consistent=True, with_exit=True,
                      campaign="camp-a", history=None):
        out = os.path.join(tmp, "evidence")
        os.makedirs(out, exist_ok=True)
        checks = [{"name": "disk_free_gb", "value": 3.75, "pass": disk_pass, "waived": waived},
                  {"name": "dataroot_policy", "value": "D:\\x\\soak-data", "pass": True}]
        pre = {"run_id": "r-test", "pass": disk_pass or waived, "checks": checks}
        if campaign:
            pre["campaign_id"] = campaign
        with open(os.path.join(out, "precheck.json"), "w", encoding="utf-8") as f:
            json.dump(pre, f)
        with open(os.path.join(out, "run.csv"), "w", encoding="utf-8") as f:
            f.write("run_id,wall_ts,mono_elapsed_s,private_mb,workingset_mb,cpu_pct,saved_keys,json_kb,alive\n")
            f.write('r-test,2026-12-15T00:00:00,10.0,1,2,0.1,10,1.0,1\n')
        if with_exit:
            ex = {"run_id": "r-test", "duration_s": duration,
                  "exit_code_raw": mapped, "exit_code_mapped": mapped,
                  "exit_code_kernel": mapped, "exit_code_observer": mapped,
                  "exit_code_source": source}
            # consistent="MISSING" 表示整条键缺失；None 表示 null；字符串照写
            if consistent != "MISSING":
                ex["exit_code_consistent"] = consistent
            if campaign:
                ex["campaign_id"] = campaign
            with open(os.path.join(out, "exit.json"), "w", encoding="utf-8") as f:
                json.dump(ex, f)
        s, sv, t = counts
        with open(os.path.join(out, "final.json"), "w", encoding="utf-8") as f:
            json.dump({"run_id": "r-test", "sent": s, "saved": sv, "total": t}, f)
        if history:
            for rid, hd in history.items():
                d = os.path.join(out, "history", rid)
                os.makedirs(d, exist_ok=True)
                camp = hd.get("campaign", campaign)
                hex_ = {"run_id": rid, "duration_s": hd.get("duration", 0.0),
                        "exit_code_mapped": hd.get("mapped", 0),
                        "exit_code_kernel": hd.get("mapped", 0),
                        "exit_code_observer": hd.get("mapped", 0),
                        "exit_code_source": hd.get("source", "kernel"),
                        "exit_code_consistent": hd.get("consistent", True)}
                if camp:
                    hex_["campaign_id"] = camp
                with open(os.path.join(d, "exit.json"), "w", encoding="utf-8") as f:
                    json.dump(hex_, f)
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
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "PASS", rep)
            self.assertEqual(rc, 0)

    def test_waived_disk_is_fail(self):
        """问题二：waived 不得当通过。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, disk_pass=False, waived=True)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertNotEqual(rc, 0)
            self.assertTrue(any("waived" in n for n in rep["notes"]), rep["notes"])

    def test_missing_exit_is_fail(self):
        """没有退出码不能 PASS。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, with_exit=False)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_bad_exit_code_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, mapped=11)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_fallback_exit_code_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, source="fallback", consistent=False)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_restarted_run_is_conditional(self):
        """同批次两段、都干净 → 只给 CONDITIONAL，不给 PASS。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=43200.0, counts=(5, 5, 5),
                                     history={"r-old": {"duration": 43200.0, "mapped": 0,
                                                        "campaign": "camp-a"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "CONDITIONAL", rep)
            self.assertEqual(rep["actual_seconds"], 86400.0, rep)
            self.assertEqual(rep["run_segments"], 2, rep)
            self.assertNotEqual(rc, 0)

    # ---- 本轮新增：campaign 分组 ----
    def test_old_campaign_history_not_counted(self):
        """历史旧测试不得计入本次时长。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=100.0, counts=(1, 1, 1),
                                     history={"r-yesterday": {"duration": 86400.0,
                                                              "campaign": "camp-old"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertEqual(rep["actual_seconds"], 100.0, rep)
            self.assertEqual(len(rep["segments_ignored"]), 1, rep)
            self.assertEqual(rep["segments_ignored"][0]["campaign_id"], "camp-old")

    def test_history_cannot_fill_24h(self):
        """历史旧记录不能帮当前测试凑够 24 小时。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=3600.0, counts=(1, 1, 1),
                                     history={"r-yesterday": {"duration": 82800.0,
                                                              "campaign": "camp-old"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertEqual(rep["actual_seconds"], 3600.0, rep)
            self.assertFalse(rep["reached_planned"], rep)

    def test_earlier_segment_bad_exit_is_fail(self):
        """前段退出码异常 → 最终 FAIL，不能只看最后一段。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=43200.0, counts=(5, 5, 5),
                                     history={"r-prev": {"duration": 43200.0, "mapped": 11,
                                                         "campaign": "camp-a"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertFalse(rep["exit_gate_pass"], rep)
            self.assertTrue(any("r-prev" in n for n in rep["notes"]), rep["notes"])

    def test_earlier_segment_fallback_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=43200.0, counts=(5, 5, 5),
                                     history={"r-prev": {"duration": 43200.0, "mapped": 0,
                                                         "source": "fallback",
                                                         "consistent": False,
                                                         "campaign": "camp-a"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)

    def test_missing_campaign_id_is_fail(self):
        """缺失 campaign_id 不得误判 PASS（不给参数 / 记录里也没有）。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, campaign="")
            rc, rep = self.run_verify(out, "--planned-seconds", "86400")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertTrue(any("campaign_id" in n for n in rep["notes"]), rep["notes"])

    def test_segments_without_campaign_ignored(self):
        """CLI 指定批次，但分段记录没有批次 → 不累计、判 FAIL。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, campaign="", counts=(1, 1, 1))
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertEqual(rep["actual_seconds"], 0.0, rep)
            self.assertEqual(rep["segments_ignored"][0]["reason"], "campaign-missing")

    # ---- 第三次审查：exit_code_consistent 必须明确为布尔 true ----
    def test_consistent_missing_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, consistent="MISSING")
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertFalse(rep["exit_gate_pass"], rep)
            self.assertTrue(any("consistent" in p for p in rep["segments"][0]["problems"]),
                            rep["segments"][0])

    def test_consistent_null_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, consistent=None)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertFalse(rep["exit_gate_pass"], rep)

    def test_consistent_string_true_is_fail(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, consistent="true")
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)
            self.assertFalse(rep["exit_gate_pass"], rep)
            self.assertTrue(any("consistent" in p for p in rep["segments"][0]["problems"]),
                            rep["segments"][0])

    def test_consistent_bool_true_passes(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, consistent=True)
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "PASS", rep)
            self.assertTrue(rep["exit_gate_pass"], rep)
            self.assertEqual(rep["segments"][0]["problems"], [], rep["segments"][0])

    def test_history_segment_consistent_string_true_is_fail(self):
        """历史段（本批次内）一致性写成字符串也要拦住。"""
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.make_evidence(tmp, duration=43200.0, counts=(5, 5, 5),
                                     history={"r-prev": {"duration": 43200.0, "mapped": 0,
                                                         "consistent": "true",
                                                         "campaign": "camp-a"}})
            rc, rep = self.run_verify(out, "--planned-seconds", "86400",
                                      "--campaign-id", "camp-a")
            self.assertEqual(rep["verdict"], "FAIL", rep)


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


class TestLauncherRealShortRun(unittest.TestCase):
    """R4.3：真跑 18 秒，核对两处实测暴露过的缺陷有没有修好。

    背景（VM 上实测）：① 进程退出后读 $proc.Handle 得到 null，内核退出码通道一直失效，
    exit.json 却仍写 consistent=true；② 长跑正常退出时 atexit 把数据目录一起删了，
    final.json 的 data_dir 指向不存在的目录。
    """

    def test_exit_json_channels_and_evidence_retained(self):
        # 数据根不能落在 Temp（launcher 的 dataroot_policy 会拒绝），所以建在仓库上一级
        parent = os.path.dirname(REPO)
        with tempfile.TemporaryDirectory(dir=parent, prefix="tc_r43_") as tmp:
            out = os.path.join(tmp, "evidence")
            data = os.path.join(tmp, "data")
            os.makedirs(data)
            p = run_ps(LAUNCHER, ["-RunIdBase", "r43-short", "-Minutes", "0.3", "-Kps", "2",
                                  "-OutRoot", out, "-DataRoot", data,
                                  "-HeartbeatIntervalSeconds", "5"], timeout=240)
            exit_path = os.path.join(out, "exit.json")
            self.assertTrue(os.path.exists(exit_path), p.stdout + p.stderr)
            ex = json.loads(read_text(exit_path))
            self.assertEqual(ex.get("exit_code_channels"), 2, ex)
            self.assertIsNotNone(ex.get("exit_code_kernel"), ex)
            self.assertIs(ex.get("exit_code_consistent"), True, ex)
            self.assertIn(ex.get("exit_code_mapped"), (0, 20), ex)
            # 虚拟机被挂起/快照 stun 时要留痕：字段必须在，正常跑应该在噪声范围内
            self.assertIn("clock_gap_s", ex, ex)
            self.assertIsNotNone(ex.get("clock_gap_s"), ex)
            self.assertLess(abs(float(ex["clock_gap_s"])), 30.0, ex)

            final_path = os.path.join(out, "final.json")
            self.assertTrue(os.path.exists(final_path), p.stdout + p.stderr)
            final = json.loads(read_text(final_path))
            dd = final.get("data_dir") or ""
            self.assertTrue(os.path.isdir(dd), "证据目录退出后被删了: %s" % dd)
            self.assertTrue(os.path.isfile(os.path.join(dd, "stats.json")),
                            "stats.json 不在: %s" % dd)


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

    def test_unverified_exit_is_terminal(self):
        """R4.2：mapped=20（核心通过但有项核不了）是终态，watchdog 不许当崩溃重启。"""
        now = int(datetime.now(timezone.utc).timestamp())
        with tempfile.TemporaryDirectory(dir=SCRATCH_ROOT) as tmp:
            out = self.setup_evidence(
                tmp,
                hb={"ts": "x", "epoch": now, "pid": 999999, "stage": "running", "run_id": "r1"},
                exit_obj={"run_id": "r1", "exit_code_mapped": 20})
            p = run_ps(WATCHDOG, ["-OutRoot", out, "-DryRun"])
            self.assertEqual(p.returncode, 0, p.stderr)
            ev = self.last_event(out)
            self.assertEqual(ev["reason"], "unverified-exit", ev)
            self.assertEqual(ev["result"], "skipped", ev)
            self.assertFalse(os.path.exists(os.path.join(out, "restarts.json")),
                             "未验证态被当成崩溃重启了")

    def test_launcher_maps_unverified_to_20(self):
        """R4.2：launcher 必须把 soak_test 的退出码 2 映射成 20，不能混进 11（崩溃）。"""
        src = read_text(LAUNCHER)
        self.assertIn("if ($code -eq 2) { $mapped = 20 }", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)