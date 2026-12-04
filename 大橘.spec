# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['run_DyberPet.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['pynput.mouse._win32', 'pynput.keyboard._win32', 'qfluentwidgets', 'qframelesswindow',
                   'DyberPet.newbie_gift_ui', 'DyberPet.update_manager'],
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
    [],
    exclude_binaries=True,
    name='大橘',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['大橘.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='大橘',
)
