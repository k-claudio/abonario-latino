# -*- mode: python ; coding: utf-8 -*-
# Receita do PyInstaller para o Abonário Latino (programa numa pasta, sem console).
# Usada pelo build\make_portable.py; o banco (data\abonario_latino.db) é copiado depois, ao lado do .exe.
from pathlib import Path

ROOT = Path(SPECPATH)
UI = ROOT / "app" / "ui"

a = Analysis(
    [str(ROOT / "build" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(UI / "abonario.png"), "app/ui")],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "_pytest", "unittest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AbonarioLatino",
    icon=str(UI / "abonario.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="AbonarioLatino", upx=False)
