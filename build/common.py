"""Utilidades compartilhadas pelos scripts de construção (rede só aqui, nunca no app)."""
from __future__ import annotations

import gzip
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache"
DATA = ROOT / "data"
# Pasta de trabalho opcional (ex.: em outro disco, quando falta espaço no C:): o banco e os
# temporários grandes da construção ficam nela, e a checagem de espaço olha o disco dela.
WORK_DIR = Path(os.environ["ABONARIO_LATINO_WORK"]) if os.environ.get("ABONARIO_LATINO_WORK") else None
DB_PATH = (WORK_DIR or DATA) / "abonario_latino.db"
# Cache do Abonário em português: só leitura (de lá vem o Wikcionário em português).
ABONARIO_CACHE = ROOT.parent / "Abonario" / "cache"

sys.path.insert(0, str(ROOT))  # permite "from app.core import ..."

USER_AGENT = "AbonarioLatino-build/1.0 (offline dictionary builder)"
MIN_FREE_BYTES = 3 * 1024**3  # manter sempre pelo menos 3 GB livres no disco


def log(*args) -> None:
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def check_disk(path: Path | None = None, min_free: int = MIN_FREE_BYTES) -> None:
    free = shutil.disk_usage(path or WORK_DIR or ROOT).free
    if free < min_free:
        raise SystemExit(
            f"Espaço livre insuficiente: {free / 2**20:.0f} MB (mínimo {min_free / 2**20:.0f} MB)."
        )


def download(url: str, dest: Path, retries: int = 5, timeout: int = 60) -> Path:
    """Baixa url para dest com o curl, retomando downloads parciais.
    Não baixa de novo se já existir."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        check_disk()
        cmd = ["curl", "-sSL", "--fail", "-A", USER_AGENT, "--connect-timeout", str(timeout),
               "-C", "-", "-o", str(part), url]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            os.replace(part, dest)
            return dest
        log(f"  falha ({attempt}/{retries}) em {url}: curl {res.returncode} {res.stderr.strip()[:200]}")
        time.sleep(min(30, 2 ** attempt))
    raise RuntimeError(f"Não foi possível baixar {url}")


def download_gz(url: str, dest: Path, retries: int = 3, timeout: int = 60) -> Path:
    """Baixa url gravando já compactado em .gz (para arquivos grandes de texto).

    O curl entrega o conteúdo ao Python, que compacta enquanto recebe: o arquivo
    descompactado nunca vai inteiro para o disco. Não retoma; se falhar, recomeça do zero.
    Não baixa de novo se dest já existir."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    step = 100 * 2**20
    for attempt in range(1, retries + 1):
        check_disk()
        cmd = ["curl", "-sSL", "--fail", "--compressed", "-A", USER_AGENT,
               "--connect-timeout", str(timeout), url]
        total = 0
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc, \
                gzip.open(part, "wb", compresslevel=6) as out:
            for chunk in iter(lambda: proc.stdout.read(2**20), b""):
                out.write(chunk)
                if (total + len(chunk)) // step > total // step:
                    log(f"  {(total + len(chunk)) // 2**20} MB recebidos")
                total += len(chunk)
            err = proc.stderr.read().decode("utf-8", "replace")
            code = proc.wait()
        if code == 0 and total > 0:
            os.replace(part, dest)
            log(f"  pronto: {total / 2**20:.0f} MB recebidos, {dest.stat().st_size / 2**20:.0f} MB gravados")
            return dest
        part.unlink(missing_ok=True)  # só o pedaço incompleto deste download
        log(f"  falha ({attempt}/{retries}) em {url}: curl {code} {err.strip()[:200]}")
        time.sleep(min(30, 2 ** attempt))
    raise RuntimeError(f"Não foi possível baixar {url}")


def fetch_bytes(url: str, retries: int = 4, timeout: int = 60) -> bytes | None:
    """Retorna o conteúdo de url, ou None se 404."""
    for attempt in range(1, retries + 1):
        cmd = ["curl", "-sSL", "-A", USER_AGENT, "--connect-timeout", str(timeout),
               "--max-time", "600", "-w", "\\n%{http_code}", url]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0:
            body, _, code = res.stdout.rpartition(b"\n")
            code = code.strip().decode() or "0"
            if code == "200":
                return body
            if code == "404":
                return None
            log(f"  HTTP {code} em {url} ({attempt}/{retries})")
        else:
            log(f"  falha em {url} ({attempt}/{retries}): curl {res.returncode}")
        time.sleep(min(20, 2 ** attempt))
    return None
