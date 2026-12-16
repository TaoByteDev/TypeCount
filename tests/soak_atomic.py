# -*- coding: utf-8 -*-
"""原子写 JSON：先写 <path>.tmp，fsync，再 os.replace。

写失败的任何一步（建目录 / 打开 / json 序列化 / flush / fsync / replace）都返回 False，
并且**把临时文件清掉**——否则失败一次就在数据目录里留一份半截 `*.tmp`，
下一次 save() 的 `_clear_tmp` 要替它收拾，甚至可能被误认为有效数据。

放在独立模块里是为了能离线做真实故障注入测试（见 tests/soak_atomic_test.py）：
不碰 Win32、不碰 UI、不碰真实用户目录。
"""
import json
import os


def atomic_json(path, obj, fsync=True):
    """把 obj 原子写到 path。成功 True，失败 False（失败会尽力清理 .tmp）。"""
    if not path:
        return False
    tmp = path + ".tmp"
    ok = False
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        os.replace(tmp, path)
        ok = True
    except Exception:
        ok = False
    finally:
        if not ok:
            try:
                os.remove(tmp)
            except OSError:
                pass        # 本身是目录 / 被占用：清不掉也不改坏别的文件
    return ok