"""Roteador de Atenção — Camada #3 (Fóvea Digital).

Classifica cada arquivo e decide COMO ele é gravado no bloco:

  * imagens      → modo "fovea": detecção leve de zonas de foco (energia de
                   bordas em grade), blur na periferia + AVIF/JPEG de baixa
                   entropia.  modo "fidel": bytes originais intactos.
  * texto/código → extração de texto (alimenta o índice) + zstd.
  * pdf          → extração de texto via pypdf + zstd.
  * áudio/vídeo  → armazenamento direto (já são comprimidos; o VAD de
                   produção entraria aqui).
  * binários     → zstd em bloco independente.

No POC a "detecção" é um substituto barato (grade de energia de bordas)
do que em produção seria YOLOv8-nano/PaddleOCR via ONNX Runtime — o
contrato de interface é o mesmo: devolve caixas de foco + metadados.
"""
from __future__ import annotations

import io
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import zstandard as zstd
from PIL import Image, ImageFilter

TEXT_EXTS = {
    ".txt", ".md", ".rst", ".log", ".csv", ".json", ".xml", ".yml", ".yaml",
    ".py", ".rs", ".js", ".ts", ".tsx", ".jsx", ".go", ".c", ".h", ".cpp",
    ".java", ".sh", ".sql", ".html", ".css", ".toml", ".ini", ".cfg",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif"}
AV_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus",
           ".mp4", ".mov", ".mkv", ".webm", ".avi"}
PDF_EXTS = {".pdf"}

# Zonas de interesse para o "modo fóvea"
GRID = 16          # grade 16x16 de células
BLUR_RADIUS = 2.5  # desfoque aplicado só na periferia
FOCUS_DILATE = 1   # dilatação das caixas de foco (células)


@dataclass
class Routed:
    payload: bytes          # bytes que irão para o bloco
    codec: str              # "zstd" | "store" | "avif" | "jpeg"
    text: str = ""          # texto extraído (alimenta FTS5)
    meta: dict = field(default_factory=dict)
    elapsed_ms: float = 0.0


ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
CHUNK = 1 << 20               # 1 MiB por frame (v1.4 — ver decompress)


class CodecError(ValueError):
    """Falha de recusa do decoder com CÓDIGO estável (§7 da
    FORMATO_V1.md). É ValueError de propósito: o extract já converte
    ValueError em ArchiveError; o `codigo` é propagado por lá."""

    def __init__(self, msg: str, codigo: str):
        super().__init__(msg)
        self.codigo = codigo


_SKIPPABLE_MAGIC = b"\x50\x2a\x4d\x18"


def _zstd(data: bytes, level: int = 3) -> bytes:
    """Comprime em frames de até 1 MiB.

    O teto de expansão do extract (5000×csize + 1 MiB) cobre
    QUALQUER frame de ≤1 MiB (o constante +1 MiB ≥ saída máxima de um
    frame), então a regra nunca pode recusar o que o pack gerou —
    mesmo para zeros/logs com ratio >>5000× (bloqueio v1.4).
    """
    c = zstd.ZstdCompressor(level=level, threads=-1)
    if len(data) <= CHUNK:
        return c.compress(data)
    return b"".join(c.compress(data[i:i + CHUNK])
                    for i in range(0, len(data), CHUNK))


# ---------------------------------------------------------------- detecção
def focus_boxes(img: Image.Image) -> tuple[list[tuple[int, int, int, int]], float]:
    """Roteador de Atenção (substituto do YOLO/OCR no POC).

    Para cada célula da grade GxG calcula a média das 20 maiores
    energias de borda (robusta a linhas finas de texto/borda e
    imune a pixels isolados de ruído). Limiar adaptativo
    max(55, média + 0.6σ) separa "foco" de "periferia"; as caixas
    são dilatadas em 1 célula. Retorna caixas (col0, lin0, col1,
    lin1) em células e a razão de foco.
    """
    g = img.convert("L")
    edges = g.filter(ImageFilter.FIND_EDGES)
    w, h = edges.size
    scores: list[float] = []
    for gy in range(GRID):
        for gx in range(GRID):
            cell = edges.crop((gx * w // GRID, gy * h // GRID,
                               (gx + 1) * w // GRID, (gy + 1) * h // GRID))
            top = sorted(cell.tobytes(), reverse=True)[:20]
            scores.append(sum(top) / len(top))

    mean = sum(scores) / len(scores)
    var = sum((s - mean) ** 2 for s in scores) / len(scores)
    thr = max(55.0, mean + 0.6 * (var ** 0.5))

    cells = [[scores[y * GRID + x] > thr for x in range(GRID)]
             for y in range(GRID)]
    # dilatação para não cortar traços de texto
    dil = [[False] * GRID for _ in range(GRID)]
    for y in range(GRID):
        for x in range(GRID):
            if cells[y][x]:
                for dy in range(-FOCUS_DILATE, FOCUS_DILATE + 1):
                    for dx in range(-FOCUS_DILATE, FOCUS_DILATE + 1):
                        yy, xx = y + dy, x + dx
                        if 0 <= yy < GRID and 0 <= xx < GRID:
                            dil[yy][xx] = True

    boxes = []
    for y in range(GRID):
        x = 0
        while x < GRID:
            if dil[y][x]:
                x0 = x
                while x < GRID and dil[y][x]:
                    x += 1
                boxes.append((x0, y, x, y + 1))
            else:
                x += 1
    focus_ratio = sum(sum(1 for v in row if v) for row in dil) / (GRID * GRID)
    return boxes, focus_ratio


def fovea_image(data: bytes) -> tuple[bytes, str, dict]:
    """Compressão seletiva: sem desfoque no foco, borrado + baixa
    entropia fora dele (a nitidez global do quantizador AVIF q70 suaviza
    levemente o texto — ver README, auditoria externa)."""
    img = Image.open(io.BytesIO(data))
    img.load()
    boxes, focus_ratio = focus_boxes(img)

    # periferia desfocada (elimina ruído de sensor e derruba entropia).
    # CORREÇÃO v1.13 (auditoria visual Kimi): a máscara estava INVERTIDA
    # — as caixas de foco recebiam 0 (= blur) e a periferia ficava
    # nítida; o texto saía desfocado e focus_ratio reportava a fração
    # BORRADA, não a em foco. Agora: 255 = original (foco), 0 = blur.
    blurred = img.filter(ImageFilter.GaussianBlur(radius=BLUR_RADIUS))
    mask = Image.new("L", img.size, 0)   # 0 = desfoque (fora do foco)
    w, h = img.size
    px_mask = mask.load()
    for (c0, r0, c1, r1) in boxes:
        for yy in range(int(r0 * h / GRID), int(r1 * h / GRID)):
            for xx in range(int(c0 * w / GRID), int(c1 * w / GRID)):
                px_mask[xx, yy] = 255    # caixas de foco = original
    out = Image.composite(img, blurred, mask)

    buf = io.BytesIO()
    exif_bytes = img.info.get("exif", b"")
    codec = "avif"
    try:
        try:
            out.save(buf, format="AVIF", quality=70, speed=6, exif=exif_bytes)
        except TypeError:  # build do Pillow sem suporte a exif em AVIF
            out.save(buf, format="AVIF", quality=70, speed=6)
    except Exception:
        codec = "jpeg"
        if out.mode in ("RGBA", "P"):
            out = out.convert("RGB")
        try:
            out.save(buf, format="JPEG", quality=72, optimize=True, exif=exif_bytes)
        except TypeError:
            out.save(buf, format="JPEG", quality=72, optimize=True)
    meta = {
        "focus_ratio": round(focus_ratio, 3),
        "focus_boxes": len(boxes),
        "engine": "edge-grid-poc",
    }
    return buf.getvalue(), codec, meta


# ---------------------------------------------------- variante uniforme
# Opção 2 da auditoria v1.16: AVIF uniforme com q POR IMAGEM buscado
# até bater o SSIM alvo (o mesmo q dá 0.987 em foto_03 e 0.919 em
# foto_01 — número fixo força o usuário a adivinhar). Sem blur/máscara.
AVIF_Q_GRID = [97, 95, 93, 90, 87, 85, 82, 80, 77, 75, 72, 70, 67,
               65, 62, 60, 57, 55, 52, 50, 47, 45, 42, 40, 37, 35,
               32, 30, 27, 25, 22, 20, 17, 15,
               # piso da grade (auditoria v1.17): documentos fáceis
               # chegam a0,99 já em q15 — q baixo captura a economia
               13, 11, 9, 7, 5, 3, 1]

SSIM_MAX_SIDE = 1024
"""Lado máximo do SSIM da busca — mesmo critério do benchmark.
Foto12 MP em tamanho cheio no skimage dava1,7 GB de RSS (auditoria
v1.17); em luminância ≤1024 o pico é ~20× menor. O ENCODE continua
em tamanho cheio (é o payload); só a MEDIÇÃO reduz."""


def _luma_small(img: Image.Image):
    """Luminância reduzida (≤ SSIM_MAX_SIDE) como uint8."""
    import numpy as np
    l = img.convert("L")
    w, h = l.size
    if max(w, h) > SSIM_MAX_SIDE:
        sc = SSIM_MAX_SIDE / max(w, h)
        l = l.resize((max(1, round(w * sc)), max(1, round(h * sc))),
                     Image.BILINEAR)
    return np.asarray(l)


def _ssim_small(ref_small, b: Image.Image) -> float:
    from skimage.metrics import structural_similarity
    # uint8 (sem cast p/ float): skimage infere data_range=255
    return float(structural_similarity(ref_small, _luma_small(b)))


def _avif(img: Image.Image, q: int, exif: bytes) -> bytes:
    buf = io.BytesIO()
    try:
        img.save(buf, format="AVIF", quality=q, speed=6, exif=exif)
    except TypeError:  # build do Pillow sem suporte a exif em AVIF
        img.save(buf, format="AVIF", quality=q, speed=6)
    return buf.getvalue()


def _ssim_full_tiled(a: Image.Image, b: Image.Image,
                     tile: int = 1024) -> float:
    """SSIM em TAMANHO CHEIO ladrilhado (1024², média ponderada p/ px).

    O pico de1,7 GB da v1.17 vinha de ler a imagem inteira em ponto
    flutuante no skimage; por ladrilho o float64 é ~8 MB — mesma
    métrica, memória constante. Ladrilhos <7 px (win_size) são
    ignorados; sem nenhum válido, cai no reduzido.
    """
    import numpy as np
    from skimage.metrics import structural_similarity
    la, lb = a.convert("L"), b.convert("L")
    w, h = la.size
    acc, wsum = 0.0, 0
    for y0 in range(0, h, tile):
        for x0 in range(0, w, tile):
            box = (x0, y0, min(x0 + tile, w), min(y0 + tile, h))
            aa = np.asarray(la.crop(box))
            bb = np.asarray(lb.crop(box))
            if min(aa.shape) < 7:
                continue
            peso = aa.shape[0] * aa.shape[1]
            acc += float(structural_similarity(aa, bb)) * peso
            wsum += peso
    if not wsum:
        return _ssim_small(_luma_small(a), b)
    return acc / wsum


def uniform_image(data: bytes, target_ssim: float = 0.96,
                  scale: str = "full") -> tuple[bytes, str, dict]:
    """AVIF uniforme atingindo `target_ssim` por busca binária no q.

    `scale` (auditoria v1.18 — o alvo em ≤1024 ficava frouxo):
      * ``full`` (padrão) — SSIM em tamanho cheio LADRILHADO: o alvo
        vale o que se vê, memória constante;
      * ``1024`` — luminância reduzida (qualidade "em tamanho de
        tela", mais barata; esconde perdas de textura fina).
    Duas fases no full: a busca reduzida acha q₀ barato; verifica-se
    q₀ cheio e sobe a grade até atingir. `meta.ssim_scale` grava a
    escala usada. Devolve o MENOR q que atinge (melhor esforço se
    nenhum chega). Campo extra `fovea.policy=uniform` (FORMATO §2).
    """
    if scale not in ("full", "1024"):
        raise ValueError(f"scale desconhecido: {scale!r}")
    img = Image.open(io.BytesIO(data))
    img.load()
    exif = img.info.get("exif", b"")
    ref_small = _luma_small(img)
    cache: dict[int, bytes] = {}       # fase2 reusa os encodes da fase1

    def _payload(q: int) -> bytes:
        if q not in cache:
            cache[q] = _avif(img, q, exif)
        return cache[q]

    def _ssim_at(idx: int, full: bool) -> float:
        cand = Image.open(io.BytesIO(_payload(AVIF_Q_GRID[idx])))
        return (_ssim_full_tiled(img, cand) if full
                else _ssim_small(ref_small, cand))

    # fase1 — reduzida: menor q (maior índice) que atinge o alvo
    lo, hi = 0, len(AVIF_Q_GRID) - 1
    idx_alvo, idx_fb, s_fb = None, None, -1.0
    while lo <= hi:
        mid = (lo + hi) // 2
        s = _ssim_at(mid, full=False)
        if s >= target_ssim:
            idx_alvo = mid
            lo = mid + 1
        else:
            if s > s_fb:
                idx_fb, s_fb = mid, s
            hi = mid - 1
    base = idx_alvo if idx_alvo is not None else idx_fb

    if scale == "1024":
        if base is None:               # grade vazia (impossível)
            base, s = 0, 0.0
        elif idx_alvo is not None:
            s = _ssim_at(base, full=False)
        else:
            s = s_fb
        payload, q = _payload(AVIF_Q_GRID[base]), AVIF_Q_GRID[base]
        meta_ssim, escala = s, "1024"
    else:
        # fase2 — full ladrilhado em [0, base] (q ≥ q₀; cacheados)
        lo, hi = (0, base) if base is not None else (0, 0)
        idx_full, s_full = None, 0.0
        idx_ffb, s_ffb = None, -1.0
        while lo <= hi:
            mid = (lo + hi) // 2
            s = _ssim_at(mid, full=True)
            if s >= target_ssim:
                idx_full, s_full = mid, s
                lo = mid + 1           # tenta q menor (índice maior)
            else:
                if s > s_ffb:
                    idx_ffb, s_ffb = mid, s
                hi = mid - 1
        if idx_full is not None:
            escolhido, meta_ssim = idx_full, s_full
        elif idx_ffb is not None:
            escolhido, meta_ssim = idx_ffb, s_ffb
        else:                          # grade vazia (impossível)
            escolhido, meta_ssim = base or 0, 0.0
        q = AVIF_Q_GRID[escolhido]
        payload = _payload(q)
        escala = "full"

    return payload, "avif", {
        "avif_q": q,
        "ssim": round(meta_ssim, 4),
        "ssim_scale": escala,
        "target_ssim": target_ssim,
        "engine": "uniform-ssim",
    }


# ------------------------------------------------------------ extrações
def extract_text(path: Path, data: bytes) -> str:
    ext = path.suffix.lower()
    try:
        if ext in TEXT_EXTS:
            return data.decode("utf-8", errors="replace")
        if ext in PDF_EXTS:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        if ext in IMAGE_EXTS:
            # OCR (tesseract) sobre os bytes ORIGINAIS — plug-in da
            # Camada #4; alimenta o FTS5 com o texto visível da foto.
            from .ocr import ocr_image
            return ocr_image(data)
    except Exception:
        return ""
    return ""


def exif_meta(path: Path, data: bytes) -> dict:
    if path.suffix.lower() not in IMAGE_EXTS:
        return {}
    meta: dict = {}
    try:
        img = Image.open(io.BytesIO(data))
        exif = img.getexif()
        if dt := exif.get(306):
            meta["datetime"] = str(dt)
        gps = exif.get_ifd(0x8825)
        if gps:
            def _rat(v):
                return float(v[0]) / float(v[1]) if isinstance(v, tuple) else float(v)
            try:
                lat = _rat(gps[2]) * (1.0 if gps.get(1) == "N" else -1.0)
                lon = _rat(gps[4]) * (1.0 if gps.get(3) == "E" else -1.0)
                meta["gps"] = [round(lat, 5), round(lon, 5)]
            except Exception:
                pass
        if make := exif.get(271):
            meta["camera"] = str(make)
    except Exception:
        pass
    return meta


# ------------------------------------------------------------- roteador
def route(path: Path, data: bytes, mode: str,
          target_ssim: float | None = None,
          ssim_scale: str = "full") -> Routed:
    """Aplica a política do modo ('fidel' | 'fovea') e devolve o bloco.

    `target_ssim` (só no modo fovea) liga a variante UNIFORME da
    auditoria v1.16: AVIF com q por imagem buscado até o SSIM alvo,
    sem blur/máscara (ausente = roteador de atenção, como sempre).
    `ssim_scale` = 'full' (cheio ladrilhado) ou '1024' (tela).
    """
    t0 = time.perf_counter()
    ext = path.suffix.lower()
    text = extract_text(path, data)
    meta: dict = {"original_size": len(data)}
    if ext in IMAGE_EXTS and text:
        meta["ocr_chars"] = len(text)
    meta.update(exif_meta(path, data))

    if ext in IMAGE_EXTS and mode == "fovea" and target_ssim is not None:
        try:
            payload, codec, fmeta = uniform_image(
                data, target_ssim, scale=ssim_scale)
            if len(payload) < len(data) * 0.9:
                meta.update(fmeta)
                return Routed(payload, codec, text, meta,
                              (time.perf_counter() - t0) * 1000)
        except Exception as e:
            meta["uniform_error"] = str(e)
        return Routed(data, "store", text, meta,
                      (time.perf_counter() - t0) * 1000)

    if ext in IMAGE_EXTS and mode == "fovea":
        try:
            payload, codec, fmeta = fovea_image(data)
            # só troca se realmente economizou
            if len(payload) < len(data) * 0.9:
                meta.update(fmeta)
                return Routed(payload, codec, text, meta,
                              (time.perf_counter() - t0) * 1000)
        except Exception as e:
            meta["fovea_error"] = str(e)
        return Routed(data, "store", text, meta,
                      (time.perf_counter() - t0) * 1000)

    if ext in IMAGE_EXTS:            # modo fiel: intocável
        return Routed(data, "store", text, meta,
                      (time.perf_counter() - t0) * 1000)

    if ext in AV_EXTS:               # já comprimidos; VAD é plug-in de produção
        meta["note"] = "store (Silero VAD: plug-in de produção)"
        return Routed(data, "store", text, meta,
                      (time.perf_counter() - t0) * 1000)

    # texto, código, pdf, binários → zstd em bloco independente
    payload = _zstd(data, 3 if ext in (TEXT_EXTS | PDF_EXTS) else 6)
    codec = "zstd"
    return Routed(payload, codec, text, meta,
                  (time.perf_counter() - t0) * 1000)


DECODE_STEP = 512
"""Bytes por pedaço na decodificação incremental.

Limita o estouro de uma única chamada: cada bloco zstd produz no
máximo 128 KiB e o pior caso é ~4 B por bloco (RLE) → pico
transitório ≤ DECODE_STEP × 32 KiB ≈ 16 MiB.
"""


def decompress(src, codec: str, usize: int | None = None,
               sink: callable = None, src_len: int | None = None):
    """Descompacta um bloco (1..N frames) com proteção incremental.

    `src` é `bytes` (pack/testes) OU um file-like com `.read(n)` — nesse
    caso `src_len` (tamanho do bloco) é obrigatório e os frames são lidos
    da fonte em janela deslizante: o payload NUNCA é copiado inteiro
    (v1.6 — fim do O(n²) por recorte de `remaining` e do RSS de bloco
    inteiro na extração).

    Regras (pós-auditoria v1.6 — comportamentos verificados
    empiricamente no python-zstandard 0.25):

    * Janela `bytearray` com índice de posição (`bpos`) e compactação
      amortizada — sem `remaining = unused + restante` (era O(n²)).
    * Decodificação em pedaços de `DECODE_STEP` com guarda de expansão
      sobre o input CONSUMIDO do frame: `saída_frame ≤ consumido ×
      5000 + 1 MiB` — fecha enchimento e o loop `-1` (`consumido > 0`
      garante terminação; frame truncado na fonte é recusado).
    * FRAME DECLARA (`fcs ≥ 0`): pre-checks com as mensagens preservadas
      (v1.2/v1.3): `fcs > usize` (frame 1), `fcs > teto`,
      `soma + fcs > usize`; depois `fcs == saída`.
    * FRAME SEM tamanho (`-1`): aceito com a mesma guarda (paridade
      v1.3; o pack não gera).
    * `usize` total exato no fim. `sink(chunk)` recebe a saída
      (extract em disco com sha256 incremental); sem sink, retorna
      `bytes`. `usize=None` é o uso interno do pack.

    Comprimidos sem expansão (store/avif/jpeg) são repassados como estão.
    """
    if codec != "zstd":
        data = src if isinstance(src, (bytes, bytearray, memoryview)) \
            else src.read(-1)
        data = bytes(data)
        if sink is not None:
            sink(data)
            return len(data)
        return data

    if isinstance(src, (bytes, bytearray, memoryview)):
        view = memoryview(src)
        base = 0

        def read(n: int) -> bytes:
            nonlocal base
            chunk = view[base:base + n]
            base += len(chunk)
            return bytes(chunk)

        total_len = len(view)
    else:
        if src_len is None:
            raise ValueError("src_len obrigatório para fonte em stream")
        read = src.read
        total_len = src_len

    d = zstd.ZstdDecompressor()
    acc = bytearray() if sink is None else None
    total = 0
    frame_no = 0
    buf = bytearray()          # janela deslizante
    bpos = 0                   # início do frame atual na janela
    unread = total_len         # bytes ainda não lidos da fonte

    def _fill_to(index: int) -> None:
        """Garante len(buf) ≥ index lendo da fonte (chunks de 1 MiB)."""
        nonlocal unread
        while len(buf) < index and unread > 0:
            chunk = read(min(1 << 20, unread))
            if not chunk:
                break
            buf.extend(chunk)
            unread -= len(chunk)

    def _emit(po: bytes, frame_out: int, fed: int) -> int:
        nonlocal total
        if not po:
            return frame_out
        frame_out += len(po)
        total += len(po)
        if frame_out > fed * 5000 + (1 << 20):
            raise CodecError(
                f"expansão de {frame_out} B após {fed} B de frame excede "
                "o teto (5000× + 1 MiB) — bomba recusada", codigo="ERR_BOMBA")
        if usize is not None and total > usize:
            raise CodecError(f"descompactado {total} B > usize {usize} B",
                             codigo="ERR_TOTAL")
        if sink is not None:
            sink(po)
        else:
            acc.extend(po)
        return frame_out

    while bpos < len(buf) or unread > 0:
        _fill_to(bpos + 14)                 # magic + cabeçalho máximo
        left = len(buf) - bpos + unread     # bytes lógicos restantes

        if len(buf) - bpos < 4:
            n_left = len(buf) - bpos        # unread == 0 aqui
            if frame_no == 0:
                raise CodecError(
                    "payload não começa com o magic zstd padrão "
                    "(skippable ou lixo na frente — recusado)",
                    codigo="ERR_FRAME_MAGIC")
            raise CodecError(
                f"{n_left} B de dados após um frame zstd "
                "(lixo ou skippable — recusado)",
                codigo=("ERR_FRAME_SKIPPABLE"
                        if bytes(buf[bpos:bpos + 4]) == _SKIPPABLE_MAGIC
                        else "ERR_FRAME_TRAILING"))
        if buf[bpos:bpos + 4] != ZSTD_MAGIC:
            if frame_no == 0:
                raise CodecError(
                    "payload não começa com o magic zstd padrão "
                    "(skippable ou lixo na frente — recusado)",
                    codigo="ERR_FRAME_MAGIC")
            raise CodecError(
                f"{left} B de dados após um frame zstd "
                "(lixo ou skippable — recusado)",
                codigo=("ERR_FRAME_SKIPPABLE"
                        if buf[bpos:bpos + 4] == _SKIPPABLE_MAGIC
                        else "ERR_FRAME_TRAILING"))

        cap_now = left * 5000 + (1 << 20)
        try:
            fcs = zstd.frame_content_size(memoryview(buf)[bpos:])
        except Exception:
            fcs = -1

        if fcs >= 0:
            # pre-checks ANTES do decode (mensagens v1.2/v1.3 preservadas)
            if frame_no == 0 and usize is not None and fcs > usize:
                raise CodecError(
                    f"frame declara {fcs} B, mas usize={usize} B",
                    codigo="ERR_USIZE")
            if fcs > cap_now:
                raise CodecError(
                    f"frame declara {fcs} B > teto {cap_now} B — bomba "
                    "recusada antes de alocar", codigo="ERR_TETO")
            if usize is not None and total + fcs > usize:
                raise CodecError(
                    f"frames somariam {total + fcs} B > usize {usize} B "
                    "— recusado", codigo="ERR_SOMA")

        # ---- decode incremental com guarda sobre o input consumido ----
        dobj = d.decompressobj()
        fed = 0
        frame_out = 0
        while True:
            target = bpos + fed + DECODE_STEP
            if len(buf) < target and unread > 0:
                _fill_to(target)
            take = min(DECODE_STEP, len(buf) - (bpos + fed))
            if take <= 0:
                break
            piece = buf[bpos + fed:bpos + fed + take]
            fed += take
            try:
                po = dobj.decompress(piece)
            except zstd.ZstdError as e:
                raise CodecError(f"falha ao decodificar frame: {e}",
                                 codigo="ERR_FRAME") from e
            frame_out = _emit(po, frame_out, fed)
            if dobj.eof:
                break
        try:
            po = dobj.flush()
        except zstd.ZstdError as e:
            raise CodecError(f"falha ao decodificar frame: {e}",
                             codigo="ERR_FRAME") from e
        frame_out = _emit(po, frame_out, fed)
        if not dobj.eof:
            raise CodecError("frame zstd truncado (fonte esgotada)",
                             codigo="ERR_FRAME_TRUNC")

        unused = dobj.unused_data or b""
        consumed = fed - len(unused)
        if consumed <= 0:
            raise CodecError("frame zstd não consumiu bytes (corrompido)",
                             codigo="ERR_FRAME")
        bpos += consumed
        if bpos >= (4 << 20):               # compactação amortizada O(n)
            del buf[:bpos]
            bpos = 0

        if fcs >= 0 and frame_out != fcs:
            raise CodecError(
                f"frame declara {fcs} B, mas produziu {frame_out} B",
                codigo="ERR_FRAME_FCS")
        if fcs >= 0 and frame_no == 0 and usize is not None \
                and bpos >= len(buf) and unread == 0 and fcs != usize:
            # frame único com fcs ≠ usize (mensagem legada v1.2/v1.3)
            raise CodecError(
                f"frame declara {fcs} B, mas usize={usize} B",
                codigo="ERR_USIZE")
        frame_no += 1

    if usize is not None and total != usize:
        raise CodecError(f"descompactado {total} B != usize {usize} B",
                         codigo="ERR_TOTAL")
    if sink is not None:
        return total
    return bytes(acc)
