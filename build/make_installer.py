"""Gera o instalador do Abonário Latino com o Inno Setup (ISCC), a partir de dist\\AbonarioLatino.

    .venv\\Scripts\\python -X utf8 build\\make_installer.py

Rode antes o make_portable.py, que gera dist\\AbonarioLatino com o banco. O ISCC.exe é procurado
na variável INNO_ISCC, no Inno Setup 7 ou 6 instalado só para o usuário e nos Arquivos de
Programas. O nome com acento vai pela linha de comando (/DMyAppName), porque o .iss é só ASCII.
Saída: release\\AbonarioLatino-<versão>-instalador.exe. O instalador não é executado aqui.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from common import ROOT, WORK_DIR, check_disk, log
from app import __version__

ISS = ROOT / "build" / "abonario_latino.iss"
# com a pasta de trabalho (ABONARIO_LATINO_WORK), a montagem e o instalador ficam nela
APP_DIR = (WORK_DIR or ROOT) / "dist" / "AbonarioLatino"
RELEASE = (WORK_DIR or ROOT) / "release"
APP_NAME = "Abonário Latino"


def find_iscc() -> Path:
    cands = [os.environ.get("INNO_ISCC", "")]
    for base in (os.environ.get("LOCALAPPDATA", "") and os.environ["LOCALAPPDATA"] + r"\Programs",
                 os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        if base:
            cands += [rf"{base}\Inno Setup {v}\ISCC.exe" for v in ("7", "6")]
    for c in cands:
        if c and Path(c).exists():
            return Path(c)
    sys.exit("ISCC.exe (Inno Setup) não encontrado: indique o caminho na variável INNO_ISCC")


def main() -> None:
    if not ((APP_DIR / "AbonarioLatino.exe").exists() and (APP_DIR / "abonario_latino.db").exists()):
        sys.exit("falta dist\\AbonarioLatino com o programa e o banco: rode antes o build\\make_portable.py")
    check_disk()
    RELEASE.mkdir(exist_ok=True)
    iscc = find_iscc()
    log(f"Inno Setup: {iscc}")
    subprocess.run([str(iscc), "/Qp", f"/DMyAppName={APP_NAME}", f"/DMyAppVersion={__version__}",
                    f"/DSourceDir={APP_DIR}", f"/DOutputDir={RELEASE}", str(ISS)], check=True)
    out = RELEASE / f"AbonarioLatino-{__version__}-instalador.exe"
    log(f"{out} ({out.stat().st_size / 2**20:.0f} MB)")


if __name__ == "__main__":
    main()
