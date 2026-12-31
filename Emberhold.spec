# 在项目根目录执行 python -m PyInstaller Emberhold.spec，生成独立的窗口程序。


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/ui', 'assets/ui'), ('assets/forge', 'assets/forge')],
    hiddenimports=[],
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
    name='Emberhold',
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
    icon=['assets/emberhold.ico'],
)
