# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all

block_cipher = None

pn_datas, pn_binaries, pn_hiddenimports = collect_all("pythonnet")
clr_datas, clr_binaries, clr_hiddenimports = collect_all("clr_loader")
wv_datas, wv_binaries, wv_hiddenimports = collect_all("webview")

a = Analysis(
    ["app/main.py"],
    pathex=["."],
    binaries=pn_binaries + clr_binaries + wv_binaries,
    datas=pn_datas
    + clr_datas
    + wv_datas
    + [
        ("app/web", "app/web"),
        ("assets/app_icon.ico", "assets"),
    ],
    hiddenimports=[
        "clr",
        "clr_loader",
        "pythonnet",
        "webview",
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
    ]
    + pn_hiddenimports
    + clr_hiddenimports
    + wv_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="ChzzkExplorer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/app_icon.ico",
)
