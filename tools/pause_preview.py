# -*- coding: utf-8 -*-
"""截「已暂停」状态用的预览窗：屏幕外显示 8 秒，绝不抢焦点。

用法：
    python tc_pause_preview.py
外部用 PrintWindow 按 pid 抓窗口，抓完直接结束进程即可。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["TYPECOUNT_DIR"] = os.path.join(os.environ["TEMP"], "tc_pause_data")

import typecount as tc  # noqa: E402

tc.LISTENER.set(tc.ST_PAUSED)
app = tc.App()
root = app.ensure_ui()
root.geometry("+4000+4000")
root.deiconify()
app.refresh()
print("pid", os.getpid(), flush=True)
root.after(8000, root.destroy)
root.mainloop()