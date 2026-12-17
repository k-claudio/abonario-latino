"""Gera o programa (PyInstaller) e o .zip portátil do Abonário Latino.

    .venv\\Scripts\\python -X utf8 build\\make_portable.py [--sem-zip]

1. PyInstaller com abonario_latino.spec -> dist\\AbonarioLatino (a pasta do programa). Os
   temporários do PyInstaller ficam em cache\\pyinstaller.
2. Confere que o banco já passou pelo finalize.py e copia para a pasta do programa o banco
   (data\\abonario_latino.db), a licença do código (LICENSE.txt) e o LEIA-ME.txt.
3. Compacta a pasta em release\\AbonarioLatino-<versão>-portatil.zip, sem os arquivos do
   desinstalador (unins000.*), caso a pasta tenha vindo de uma instalação.
Com --sem-zip, para no passo 2 (para testar o programa antes de compactar).
O make_installer.py usa a mesma pasta dist\\AbonarioLatino.
"""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

from common import CACHE, DB_PATH, ROOT, WORK_DIR, check_disk, log
from app import __version__

SPEC = ROOT / "abonario_latino.spec"
# com a pasta de trabalho (ABONARIO_LATINO_WORK), a montagem e o .zip ficam nela
DIST = (WORK_DIR or ROOT) / "dist"
APP_DIR = DIST / "AbonarioLatino"
WORK = (WORK_DIR or CACHE) / "pyinstaller"
RELEASE = (WORK_DIR or ROOT) / "release"

LEIA_ME = """Abonário Latino {v} — dicionário latino com abonações (offline)

Como usar
- Versão portátil (.zip): descompacte a pasta AbonarioLatino em qualquer lugar e abra
  AbonarioLatino.exe. O arquivo abonario_latino.db precisa ficar na mesma pasta do programa.
- Versão com instalador: rode AbonarioLatino-{v}-instalador.exe. Ele instala só para o seu
  usuário, sem pedir senha de administrador, e cria o atalho no menu Iniciar.
- Requisitos: Windows 10 ou 11 de 64 bits e cerca de 1,6 GB livres.

Licenças
- Só para uso não comercial: parte dos textos das abonações (DigiLibLT e outras coleções) é
  CC BY-NC-SA 4.0.
- As fontes e as licenças de cada parte estão no próprio programa, em "Fontes e licenças".
- O código do programa é GPL-3.0 (arquivo LICENSE.txt).
"""


def check_db() -> None:
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    missing = {"sentences", "cite_map", "grammar_pages"} - tables
    if missing:
        sys.exit(f"faltam tabelas no banco: {', '.join(sorted(missing))}")
    if "lexicon_known" in tables:
        sys.exit("o banco ainda tem o léxico de construção: rode antes o build\\finalize.py")


def build_app() -> None:
    check_disk()
    check_db()
    log("PyInstaller...")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--distpath", str(DIST), "--workpath", str(WORK), str(SPEC)], check=True, cwd=ROOT)
    log("copiando o banco, a licença e o LEIA-ME...")
    shutil.copy2(DB_PATH, APP_DIR / DB_PATH.name)
    shutil.copy2(ROOT / "LICENSE", APP_DIR / "LICENSE.txt")
    (APP_DIR / "LEIA-ME.txt").write_text(LEIA_ME.format(v=__version__), encoding="utf-8", newline="\r\n")
    size = sum(p.stat().st_size for p in APP_DIR.rglob("*") if p.is_file())
    log(f"programa em {APP_DIR} ({size / 2**20:.0f} MB)")


def make_zip() -> Path:
    check_disk()
    RELEASE.mkdir(exist_ok=True)
    out = RELEASE / f"AbonarioLatino-{__version__}-portatil.zip"
    tmp = out.with_name(out.name + ".tmp")
    log(f"compactando em {out.name}...")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(APP_DIR.rglob("*")):
            if p.is_file() and not p.name.lower().startswith("unins000."):
                z.write(p, Path(APP_DIR.name) / p.relative_to(APP_DIR))
    tmp.replace(out)
    log(f"{out} ({out.stat().st_size / 2**20:.0f} MB)")
    return out


if __name__ == "__main__":
    build_app()
    if "--sem-zip" not in sys.argv[1:]:
        make_zip()
