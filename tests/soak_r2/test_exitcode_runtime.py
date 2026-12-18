# -*- coding: utf-8 -*-
"""退出码归一化（R4.4）的真实运行测试。

测试对象：tests/soak_r2/launcher.ps1 里的 ConvertTo-TcSignedCode。

做法（不靠源码字符串断言）：
 1 把函数块从生产文件里原样取出来，写成临时 .ps1，交给**真实 PowerShell** 执行，
   覆盖 0 / 2 / 10 / 2147483647 / 2147483648 / 4294967295 六个值；
 2 起**真实进程**跑三种结局：正常退出（exit 2）、异常退出（exit 3）、强制终止
   （TerminateProcess 0xFFFFFFFF），同时用 kernel 通道（GetExitCodeProcess）
   和 observer 通道（真实 observer.py 写出的 events.jsonl）各取一次原始退出码，
   再用同一个生产函数归一化，断言两个通道结果一致。

不安装键盘钩子、不跑长跑、不碰真实用户数据目录；临时目录只清理本测试自己建的。
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHER = os.path.join(HERE, "launcher.ps1")
OBSERVER = os.path.join(HERE, "observer.py")
IS_WINDOWS = os.name == "nt"

POWERSHELL = shutil.which("powershell") or os.path.join(
    os.environ.get("SystemRoot", r"C:\Windows"),
    "System32", "WindowsPowerShell", "v1.0", "powershell.exe")

# ---- Win32：kernel 通道用的就是我方进程句柄，跟 launcher 同一套 API ----
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
_k32.OpenProcess.restype = ctypes.c_void_p
_k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
_k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
_k32.GetExitCodeProcess.restype = ctypes.c_int
_k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
_k32.TerminateProcess.restype = ctypes.c_int
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = ctypes.c_int


def open_query_handle(pid):
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    if not h:
        raise OSError("OpenProcess 失败 pid=%s err=%s" % (pid, ctypes.get_last_error()))
    return h


def exit_code_of(handle):
    code = ctypes.c_uint32(0)
    if not _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
        raise OSError("GetExitCodeProcess 失败 err=%s" % ctypes.get_last_error())
    return int(code.value)


def terminate_with_ffffffff(pid):
    h = _k32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    if not h:
        raise OSError("OpenProcess(TERMINATE) 失败 pid=%s" % pid)
    try:
        if not _k32.TerminateProcess(h, 0xFFFFFFFF):
            raise OSError("TerminateProcess 失败 err=%s" % ctypes.get_last_error())
    finally:
        _k32.CloseHandle(h)


def extract_function(src, name):
    """从生产源码里原样切出 function <name>(...) { ... } 这一段。"""
    lines = src.splitlines()
    head = None
    for i, line in enumerate(lines):
        if line.strip().lower().startswith("function " + name.lower() + "("):
            head = i
            break
    if head is None:
        raise AssertionError("launcher.ps1 里找不到 function %s" % name)
    for j in range(head + 1, len(lines)):
        if lines[j].rstrip() == "}":
            return "\n".join(lines[head:j + 1])
    raise AssertionError("function %s 没有闭合的 }" % name)


def map_like_launcher(code, full=True):
    """镜像 launcher.ps1 的映射规则，用来判断三类结局会不会被混成同一档。

    launcher 里是内联分支：没跑满先记 10；非 0/10 记 11；退出码 2 单独记 20。
    """
    mapped = 0
    if not full:
        mapped = 10
    if code != 0 and code != 10:
        mapped = 11
    if code == 2:
        mapped = 20
    return mapped


@unittest.skipUnless(IS_WINDOWS, "只在 Windows 上验证退出码通道")
class TestSignedCodeRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(LAUNCHER, "r", encoding="utf-8") as f:
            cls.src = f.read()
        cls.func_src = extract_function(cls.src, "ConvertTo-TcSignedCode")
        cls.tmp = tempfile.mkdtemp(prefix="tc_exitcode_rt_")
        cls.func_file = os.path.join(cls.tmp, "signed_code.ps1")
        # PowerShell 5.1 读中文注释需要 BOM
        with open(cls.func_file, "w", encoding="utf-8-sig") as f:
            f.write(cls.func_src + "\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def normalize_many(self, values):
        """真的调 PowerShell 执行生产函数，返回 {原始值: 归一化值}。"""
        argv = ",".join(str(v) for v in values)
        script = (
            ". '%s'\n"
            "foreach ($v in @(%s)) { \"$v=\" + (ConvertTo-TcSignedCode $v) }\n"
            % (self.func_file.replace("'", "''"), argv))
        script_path = os.path.join(self.tmp, "call_%d.ps1" % int(time.time() * 1000))
        with open(script_path, "w", encoding="utf-8-sig") as f:
            f.write(script)
        p = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", script_path],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, "PowerShell 执行失败：%s %s" % (p.stdout, p.stderr))
        out = {}
        for line in p.stdout.splitlines():
            line = line.strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[int(k)] = int(v)
        # 同一个值可能被传两次（kernel 与 observer 各一次），按集合比对
        self.assertEqual(set(out), set(int(v) for v in values),
                         "PowerShell 没把所有入参都算出来：%r" % p.stdout)
        return out

    def test_01_dword_table(self):
        """DWORD 全域的关键取值：正数原样，超过 int32 上界的按有符号 32 位折回来。"""
        values = [0, 2, 10, 2147483647, 2147483648, 4294967295]
        got = self.normalize_many(values)
        want = {0: 0, 2: 2, 10: 10,
                2147483647: 2147483647,
                2147483648: -2147483648,
                4294967295: -1}
        for raw in values:
            print("  signed(%d) = %d（期望 %d）" % (raw, got[raw], want[raw]))
            self.assertEqual(got[raw], want[raw], "raw=%d 归一化错了" % raw)

    # ---------------- 真实进程：三个结局 ----------------
    def _run_case(self, name, exit_delay, exit_code=None, force_kill=False):
        """起真实进程 + 真实 observer，返回 (kernel_raw, observer_raw, handle_close)。"""
        case_dir = os.path.join(self.tmp, name)
        os.makedirs(case_dir, exist_ok=True)
        run_id = "rt-" + name
        events = os.path.join(case_dir, "events.jsonl")

        code_src = ("import sys, time\n"
                    "time.sleep(%.2f)\n"
                    "sys.exit(%d)\n" % (exit_delay, 0 if force_kill else exit_code))
        target = subprocess.Popen([sys.executable, "-c", code_src])
        handle = open_query_handle(target.pid)   # 和 launcher 一样：进程还活着就抓句柄
        obs = subprocess.Popen(
            [sys.executable, OBSERVER,
             "--target-pid", str(target.pid), "--run-id", run_id,
             "--csv", os.path.join(case_dir, "run.csv"),
             "--events", events,
             "--heartbeat", os.path.join(case_dir, "observer.heartbeat"),
             "--interval", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            time.sleep(0.8)                      # 让 observer 附上去
            if force_kill:
                terminate_with_ffffffff(target.pid)
            target.wait(timeout=30)
            kernel_raw = exit_code_of(handle)
            obs.wait(timeout=30)
        finally:
            _k32.CloseHandle(handle)
            if target.poll() is None:
                target.kill()
            if obs.poll() is None:
                obs.kill()

        observer_raw = None
        with open(events, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("event") == "EXIT" and ev.get("run_id") == run_id:
                    observer_raw = int(ev["exit_code"])
        self.assertIsNotNone(observer_raw,
                             "%s：observer 没写出 EXIT 事件（%s）" % (name, events))
        return kernel_raw, observer_raw

    def test_02_channels_agree_and_not_confused(self):
        """正常退出 / 异常退出 / 强制终止：两个通道归一化后一致，三类结局不混淆。"""
        cases = {}
        cases["normal2"] = self._run_case("normal2", 1.2, exit_code=2)
        cases["abnormal3"] = self._run_case("abnormal3", 1.2, exit_code=3)
        cases["forced"] = self._run_case("forced", 60, force_kill=True)

        raws = []
        for name, (k_raw, o_raw) in cases.items():
            print("  %-10s kernel_raw=%d(0x%08X) observer_raw=%d(0x%08X)"
                  % (name, k_raw, k_raw & 0xFFFFFFFF, o_raw, o_raw & 0xFFFFFFFF))
            raws.extend([k_raw, o_raw])

        norm = self.normalize_many(raws)

        # 1) 两个通道归一化结果必须一致（同一口径才谈得上交叉核对）
        for name, (k_raw, o_raw) in cases.items():
            print("  %-10s kernel=%d observer=%d" % (name, norm[k_raw], norm[o_raw]))
            self.assertEqual(norm[k_raw], norm[o_raw],
                             "%s：kernel/observer 归一化不一致" % name)

        # 2) 三类结局的原始码与归一化结果都不能混
        k_norm = {n: norm[k] for n, (k, _o) in cases.items()}
        self.assertEqual(k_norm["normal2"], 2, "正常退出码被改了")
        self.assertEqual(k_norm["abnormal3"], 3, "异常退出码被改了")
        self.assertEqual(k_norm["forced"], -1, "强制终止必须归一化成 -1（0xFFFFFFFF）")
        self.assertEqual(len(set(k_norm.values())), 3, "三类结局的退出码混成同一档了")

        # 3) 映射之后：正常退出不落到失败档，强制终止/异常退出不落到成功档
        mapped = {n: map_like_launcher(v) for n, v in k_norm.items()}
        print("  mapped: %s" % mapped)
        self.assertEqual(mapped["normal2"], 20)
        self.assertEqual(mapped["abnormal3"], 11)
        self.assertEqual(mapped["forced"], 11)
        self.assertNotEqual(mapped["normal2"], mapped["forced"])
        self.assertNotEqual(mapped["normal2"], mapped["abnormal3"])


def main():
    suite = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("RESULT: ALL EXPECTED")
        return 0
    print("RESULT: FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())