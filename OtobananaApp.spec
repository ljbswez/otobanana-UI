# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

webview_datas, webview_binaries, webview_hiddenimports = collect_all('webview')
pythonnet_datas, pythonnet_binaries, pythonnet_hiddenimports = collect_all('pythonnet')
clr_datas, clr_binaries, clr_hiddenimports = collect_all('clr_loader')

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=webview_binaries + pythonnet_binaries + clr_binaries,
    datas=[
        ('index.html', '.'),
        ('main.py', '.'),
        ('web', 'web'),
        ('chrome-extension', 'chrome-extension'),
    ] + webview_datas + pythonnet_datas + clr_datas,
    hiddenimports=[
        'login_window',
        'desktop_pairing',
        'qrcode',
        'qrcode.image.svg',
        'cryptography',
    ] + webview_hiddenimports + pythonnet_hiddenimports + clr_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='OtobananaApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
