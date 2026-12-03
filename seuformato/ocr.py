"""OCR via tesseract — plug-in da Camada #4 (Arquivos Vivos).

Extrai o texto visível de imagens para o FTS5. Roda no pack, sobre os
bytes ORIGINAIS (antes de qualquer re-encode do modo fóvea). Se o
tesseract não está instalado ou falha, devolve "" — o POC degrada em
busca só por caminho/metadados, nunca em erro.

Produção: o próprio roteador (YOLO + PaddleOCR via crate `ort`) faz
detecção de caixas + OCR com custo zero — ver README §3.
"""
from __future__ import annotations

import shutil
import subprocess

LANGS = "por+eng"          # português + inglês (acertos de nomes)
TIMEOUT_S = 20             # folgado p/ foto grande; teto de CPU em lote
                           # (biblioteca de fotos não pode travar60 s/foto)


def available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_image(data: bytes) -> str:
    """Texto da imagem, ou "" se OCR indisponível/sem texto."""
    if not available():
        return ""
    try:
        p = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", LANGS, "--psm", "3"],
            input=data, capture_output=True, timeout=TIMEOUT_S,
        )
        if p.returncode != 0:
            return ""
        return p.stdout.decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
