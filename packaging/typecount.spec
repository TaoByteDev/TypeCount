# -*- mode: python ; coding: utf-8 -*-
# TypeCount 打包脚本（onedir）。只收主程序与两个图标，测试/工具/文档一律不进包。
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "typecount.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "assets", "typecount.ico"), "assets"),
        (os.path.join(ROOT, "assets", "typecount_paused.ico"), "assets"),
    ],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "pytest", "setuptools", "pip", "wheel", "pkg_resources",
        "PIL", "numpy", "tkinter.test", "test", "unittest",
        "sqlite3", "email", "http", "xmlrpc", "pydoc_data",
        # 程序不联网也不用哈希库：排掉 ssl / hashlib，连带省下 libcrypto / libssl
        "ssl", "_ssl", "hashlib", "_hashlib",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TypeCount",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 托盘程序，不要黑框
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "assets", "typecount.ico"),
    version=os.path.join(SPECPATH, "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TypeCount",
)