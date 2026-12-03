#!/usr/bin/env python3
"""Benchmark do .seuformato contra concorrentes reais (v4 — fases finas).

Correções das auditorias:
  * linha justa: **AVIF uniforme + tar.zst do resto** (perda + sem
    perdas no mesmo pacote);
  * SSIM por imagem (scikit-image) e ajuste do `q` do AVIF uniforme
    até empatar a qualidade perceptual com o fóvea;
  * pack em MB/s decomposto (só AVIF vs só zstd+índice);
  * relatório SEM nomes reais (pseudônimos estáveis);
  * **subprocessos por etapa**: o encoder AVIF usa ~400 MB e o
    sandbox mata processos ~500 MB — encode e SSIM nunca juntos.

Uso:  python3 benchmark.py <corpus>           # orquestra e emite md
      python3 benchmark.py <corpus> --fase F  # etapa interna
"""
from __future__ import annotations

import difflib
import hashlib
import json
import shutil
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity

from seuformato import container

WORK = Path("_bench_tmp")
N_RUNS = 3
AVIF_Q, AVIF_SPEED = 70, 6        # igual ao router do modo fovea
Q_GRID = [70, 68, 65, 62, 60, 57, 55, 52, 50, 47, 45, 42, 40,
          37, 35, 32, 30, 27, 25, 22, 20, 17, 15]
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


# ------------------------------------------------------------- utilidades
def du(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def median_time(fn, n: int = N_RUNS):
    ts, last = [], None
    for _ in range(n):
        t0 = time.perf_counter()
        last = fn()
        ts.append(time.perf_counter() - t0)
    return statistics.median(ts), last


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def read_blocks(seu: Path) -> list[dict]:
    raw = seu.read_bytes()
    hlen = struct.unpack("<I", raw[8:12])[0]
    return json.loads(raw[12:12 + hlen].decode())["blocks"]


def tree_equal(a: Path, b: Path) -> bool:
    fa = sorted(str(f.relative_to(a)) for f in a.rglob("*") if f.is_file())
    fb = sorted(str(f.relative_to(b)) for f in b.rglob("*") if f.is_file())
    if fa != fb:
        return False
    return all((a / r).read_bytes() == (b / r).read_bytes() for r in fa)


def ssim_rgb(a: Path, b: Path) -> float:
    """SSIM em luminância, maior lado ≤1024 px.

    Fotos de celular (~4000×3000) em float64 RGB estouram a memória
    (~1 GB temporário); luminância + escala reduzida é prática comum
    em avaliação de compressão e mantém todos os lados no MESMO método.
    """
    def load(p: Path) -> np.ndarray:
        im = Image.open(p).convert("L")
        if max(im.size) > 1024:
            r = 1024 / max(im.size)
            im = im.resize((max(1, int(im.size[0] * r)),
                            max(1, int(im.size[1] * r))))
        return np.asarray(im, dtype=np.uint8)
    ia, ib = load(a), load(b)
    if ia.shape != ib.shape:
        ib = np.asarray(
            Image.open(b).convert("L").resize(
                (ia.shape[1], ia.shape[0])), dtype=np.uint8)
    return float(structural_similarity(ia, ib))


def ocr(img: Path) -> str:
    # sempre decodificar via PIL p/ PNG: a extensão pode mentir
    # (extração do fovea grava AVIF com o nome .jpg original).
    # Cache em WORK — NUNCA gravar dentro do corpus (bug apontado
    # na auditoria: .ocr.png poluía a pasta medida).
    cache = WORK / "ocr_png"
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(img).encode()).hexdigest()[:16]
    src = cache / f"{img.stem}_{key}.png"
    if not src.exists():
        Image.open(img).convert("RGB").save(src, format="PNG")
    r = subprocess.run(["tesseract", str(src), "stdout", "-l", "por+eng"],
                       capture_output=True, text=True)
    return " ".join(r.stdout.split())


def fmt_size(b) -> str:
    if isinstance(b, str):
        return b
    return f"{b/1024/1024:.2f} MB" if b >= 1024 * 1024 else f"{b/1024:.0f} KB"


def fmt_t(t) -> str:
    return t if isinstance(t, str) else f"{t:.2f} s"


def make_anonymizer(corpus: Path):
    allf = sorted(f for f in corpus.rglob("*") if f.is_file())
    imgs = sorted(f for f in allf if f.suffix.lower() in IMG_EXTS)
    pdfs = sorted(f for f in allf if f.suffix.lower() == ".pdf")
    docs = sorted(f for f in allf if f.suffix.lower() == ".docx")
    others = [f for f in allf if f not in imgs and f not in pdfs
              and f not in docs]
    table = {}
    for i, f in enumerate(imgs, 1):
        table[f] = f"foto_{i:02d}{f.suffix.lower()}"
    for i, f in enumerate(pdfs, 1):
        table[f] = f"pdf_{i:02d}.pdf"
    for i, f in enumerate(docs, 1):
        table[f] = f"docx_{i:02d}.docx"
    for i, f in enumerate(others, 1):
        table[f] = f"outro_{i:02d}{f.suffix.lower()}"
    return lambda f: table.get(f, f.name)


def save_json(name: str, data) -> None:
    (WORK / name).write_text(json.dumps(data))


def load_json(name: str):
    return json.loads((WORK / name).read_text())


def corpus_parts(corpus: Path):
    allf = sorted(f for f in corpus.rglob("*") if f.is_file())
    imgs = [f for f in allf if f.suffix.lower() in IMG_EXTS]
    non = [f for f in allf if f not in imgs]
    return allf, imgs, non


def avif_loop(imgs, q: int, dest: Path, anon) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    for im in imgs:
        p = dest / Path(anon(im)).with_suffix(".avif")
        Image.open(im).convert("RGB").save(
            p, format="AVIF", quality=q, speed=AVIF_SPEED)
        total += p.stat().st_size
    return total


# ------------------------------------------------------------- fases internas
def fase_packs(corpus: Path) -> None:
    out = WORK / "out"
    out.mkdir(parents=True, exist_ok=True)
    allf, imgs, non = corpus_parts(corpus)
    rows = []

    for mode, tag in (("fidel", ".seu fidel"), ("fovea", ".seu fovea")):
        seu = out / f"corpus_{mode}.seu"

        def do_pack():
            container.pack(corpus, seu, mode=mode)
        t_pack, _ = median_time(do_pack)
        blocks = read_blocks(seu)

        def do_extract():
            dest = WORK / f"extract_{mode}"
            shutil.rmtree(dest, ignore_errors=True)
            for b in blocks:
                container.extract(str(seu), b["path"], dest / b["path"])
            return dest
        t_ext, dest = median_time(do_extract)
        if mode == "fidel":
            ok = "sim" if tree_equal(corpus, dest) else "NÃO"
        else:
            ok = "íntegro (sha256_out)"
        rows.append([tag, seu.stat().st_size, t_pack, t_ext, ok])

    tarz = out / "corpus.tar.zst"

    def do_tar():
        run(["tar", "-I", "zstd -19 -q", "-cf", str(tarz),
             "-C", str(corpus), "."])
    t_pack, _ = median_time(do_tar)

    def do_untar():
        dest = WORK / "extract_tar"
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        run(["tar", "-I", "zstd -d -q", "-xf", str(tarz), "-C", str(dest)])
        return dest
    t_ext, dest = median_time(do_untar)
    rows.append(["tar.zst (zstd -19)", tarz.stat().st_size, t_pack, t_ext,
                 "sim" if tree_equal(corpus, dest) else "NÃO"])

    sz7 = out / "corpus.7z"

    def do_7z():
        run(["7z", "a", "-t7z", "-mx=9", "-bso0", "-bsp0", str(sz7),
             str(corpus) + "/"])
    t_pack7, _ = median_time(do_7z)

    def do_un7z():
        dest = WORK / "extract_7z"
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        run(["7z", "x", f"-o{dest}", "-y", str(sz7)])
        inner = dest / corpus.name
        return inner if inner.is_dir() else dest
    t_ext7, dest = median_time(do_un7z)
    rows.append(["7z (LZMA2 mx=9)", sz7.stat().st_size, t_pack7, t_ext7,
                 "sim" if tree_equal(corpus, dest) else "NÃO"])

    resto_dir = WORK / "resto"
    shutil.rmtree(resto_dir, ignore_errors=True)
    for f in non:
        dst = resto_dir / f.relative_to(corpus)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    resto_tarz = out / "resto.tar.zst"
    run(["tar", "-I", "zstd -19 -q", "-cf", str(resto_tarz),
         "-C", str(resto_dir), "."])

    save_json("fase_packs.json", {
        "rows": rows, "resto_size": resto_tarz.stat().st_size,
        "orig": du(corpus), "n_files": len(allf),
        "imgs_total": sum(f.stat().st_size for f in imgs),
        "n_imgs": len(imgs),
        "fovea_sz": rows[1][1], "fovea_t": rows[1][2],
        "fidel_t": rows[0][2],
    })


def fase_avifq(corpus: Path, q: int) -> None:
    """Só gera os AVIFs de um q (pico ~400 MB, isolado)."""
    anon = make_anonymizer(corpus)
    _, imgs, _ = corpus_parts(corpus)
    t0 = time.perf_counter()
    total = avif_loop(imgs, q, WORK / "out" / f"avif_q{q}", anon)
    save_json(f"avif_q{q}.json", {"q": q, "total": total,
                                  "t": time.perf_counter() - t0})


def fase_ssimq(corpus: Path, q: int) -> None:
    """Só calcula o SSIM das imagens contra um q (leve)."""
    anon = make_anonymizer(corpus)
    _, imgs, _ = corpus_parts(corpus)
    ssims = []
    for im in imgs:
        a = WORK / "out" / f"avif_q{q}" / Path(anon(im)).with_suffix(".avif")
        ssims.append([anon(im), ssim_rgb(im, a)])
    save_json(f"ssim_q{q}.json",
              {"q": q, "ssims": ssims,
               "mean": statistics.mean(s for _, s in ssims)})


def fase_qualidade(corpus: Path) -> None:
    """SSIM do fovea + escolha do q empatado + OCR."""
    out = WORK / "out"
    anon = make_anonymizer(corpus)
    _, imgs, _ = corpus_parts(corpus)

    fovea_imgs = {}
    for im in imgs:
        p = WORK / "fovea_imgs" / anon(im)
        p.parent.mkdir(parents=True, exist_ok=True)
        container.extract(str(out / "corpus_fovea.seu"),
                          str(im.relative_to(corpus)), p)
        fovea_imgs[im] = p
    ssim_fovea_rows = [[anon(im), ssim_rgb(im, fovea_imgs[im])]
                       for im in imgs]
    ssim_fovea = statistics.mean(s for _, s in ssim_fovea_rows)

    means = {q: load_json(f"ssim_q{q}.json")["mean"] for q in Q_GRID}
    best_q = min(means, key=lambda q: abs(means[q] - ssim_fovea))

    q70 = {a: s for a, s in load_json("ssim_q70.json")["ssims"]}
    qstar = {a: s for a, s in load_json(f"ssim_q{best_q}.json")["ssims"]}
    ssim_rows = [[a, dict(ssim_fovea_rows)[a], q70[a], qstar[a]]
                 for a, _ in ssim_fovea_rows]

    ocr_rows, ratios_f, ratios_u = [], [], []
    for im in imgs:
        ref = ocr(im)
        if len(ref) < 20:
            ocr_rows.append([anon(im), "—", "—"])
            continue
        # autojunk=False: com o padrão (True), textos >200 chars zeram
        # a similaridade — bug apontado na auditoria
        rf = difflib.SequenceMatcher(
            None, ref, ocr(fovea_imgs[im]), autojunk=False).ratio()
        ru = difflib.SequenceMatcher(
            None, ref, ocr(out / "avif_q70" /
                           Path(anon(im)).with_suffix(".avif")),
            autojunk=False).ratio()
        ratios_f.append(rf)
        ratios_u.append(ru)
        ocr_rows.append([anon(im), f"{rf:.1%}", f"{ru:.1%}"])

    save_json("fase_qualidade.json", {
        "ssim_fovea": ssim_fovea, "best_q": best_q,
        "ssim_star": means[best_q], "ssim_rows": ssim_rows,
        "ocr_rows": ocr_rows, "ratios_f": ratios_f,
        "ratios_u": ratios_u,
    })


# ------------------------------------------------------------- montagem
def montar(corpus: Path) -> None:
    pk = load_json("fase_packs.json")
    ql = load_json("fase_qualidade.json")
    orig = pk["orig"]
    resto_size = pk["resto_size"]
    best_q = ql["best_q"]
    avif70_total = load_json("avif_q70.json")["total"]
    avif_star_total = load_json(f"avif_q{best_q}.json")["total"]
    t_avif70 = load_json("avif_q70.json")["t"]
    ssim_star = ql["ssim_star"]
    ssim_fovea = ql["ssim_fovea"]

    rows = list(pk["rows"])
    rows.append([f"AVIF uniforme q{AVIF_Q} + tar.zst(resto)",
                 avif70_total + resto_size, f"{t_avif70:.2f}s só AVIF",
                 "—", "perda (fotos) + sem perdas (resto)"])
    rows.append([f"AVIF uniforme q{best_q} (SSIM≈fovea) + tar.zst(resto)",
                 avif_star_total + resto_size, "—", "—",
                 "perda (fotos) + sem perdas (resto)"])

    L = ["# Benchmark .seuformato — corpus real (v4)\n"]
    L.append(f"Corpus: **{pk['n_files']} arquivos, {fmt_size(orig)}** "
             f"({pk['n_imgs']} imagens, {fmt_size(pk['imgs_total'])} em "
             f"fotos). Arquivos anonimizados. Tempos = mediana de {N_RUNS}.\n")
    L.append("## Pacotes inteiros\n")
    L.append("| Formato | Tamanho | % original | Pack | Extract | Íntegro |")
    L.append("|---|---|---|---|---|---|")
    for name, size, tp, te, ok in rows:
        pct = ("—" if isinstance(size, str)
               else f"{100*size/orig:.1f}%")
        L.append(f"| {name} | {fmt_size(size)} | {pct} | {fmt_t(tp)} | "
                 f"{fmt_t(te)} | {ok} |")
    L.append("")
    L.append("## A pergunta decisiva: mesma qualidade perceptual\n")
    L.append(f"* SSIM médio do **.seu fovea** vs original: "
             f"**{ssim_fovea:.4f}**")
    L.append(f"* AVIF uniforme ajustado até empatar: **q{best_q}** "
             f"(SSIM {ssim_star:.4f})\n")
    L.append("| Alternativa | Tamanho | vs .seu fovea |")
    L.append("|---|---|---|")
    fovea_sz = pk["fovea_sz"]
    for name, size, *_ in rows:
        if "AVIF" in name and isinstance(size, int):
            delta = size - fovea_sz
            sign = "+" if delta > 0 else ""
            L.append(f"| {name} | {fmt_size(size)} | "
                     f"{sign}{fmt_size(delta)} "
                     f"({100*delta/fovea_sz:+.1f}%) |")
    L.append("")
    L.append("## SSIM por imagem (original vs processado)\n")
    L.append("| Imagem | .seu fovea | AVIF q70 | AVIF q ajustado |")
    L.append("|---|---|---|---|")
    for r in ql["ssim_rows"]:
        L.append(f"| {r[0]} | {r[1]:.4f} | {r[2]:.4f} | {r[3]:.4f} |")
    m70 = statistics.mean(r[2] for r in ql["ssim_rows"])
    L.append(f"| **média** | **{ssim_fovea:.4f}** | **{m70:.4f}** | "
             f"**{ssim_star:.4f}** |")
    L.append("")
    L.append("## OCR (tesseract por+eng) — similaridade vs OCR do original\n")
    L.append("| Imagem | Fovea | AVIF q70 |")
    L.append("|---|---|---|")
    for r in ql["ocr_rows"]:
        L.append(f"| {r[0]} | {r[1]} | {r[2]} |")
    if ql["ratios_f"]:
        L.append(f"| **média** | **{statistics.mean(ql['ratios_f']):.1%}** | "
                 f"**{statistics.mean(ql['ratios_u']):.1%}** |")
    L.append("")
    L.append("## Desempenho do pack\n")
    mb = orig / 1024 / 1024
    L.append(f"* `.seu fovea`: {pk['fovea_t']:.2f} s = "
             f"**{mb/pk['fovea_t']:.2f} MB/s**")
    L.append(f"* decomposição: só conversão AVIF das imagens = "
             f"{t_avif70:.2f} s; só zstd+índice (fidel) = "
             f"{pk['fidel_t']:.2f} s ≈ {mb/pk['fidel_t']:.2f} MB/s")
    rate = mb / pk["fovea_t"]
    L.append(f"* projeção biblioteca de 10 GB (proporção do corpus): "
             f"**{10*1024/rate/3600:.1f} h** só de pack fovea")
    if best_q == min(Q_GRID) and ssim_star > ssim_fovea + 0.01:
        L.append(f"* ⚠️ empate de SSIM **fora do grid** (q{best_q} ainda "
                 f"acima do fovea) — mais perda seria necessária\n")
    L.append("")
    txt = "\n".join(L)
    Path("benchmark_resultado.md").write_text(txt)
    print(txt)


# ------------------------------------------------------------- orquestração
def self_run(corpus: Path, *args: str) -> None:
    subprocess.run([sys.executable, str(Path(__file__).resolve()),
                    str(corpus), *args], check=True)


def main() -> None:
    corpus = Path(sys.argv[1]).resolve()
    if "--fase" in sys.argv:
        fase = sys.argv[sys.argv.index("--fase") + 1]
        WORK.mkdir(exist_ok=True)
        if fase == "packs":
            fase_packs(corpus)
        elif fase.startswith("avifq:"):
            fase_avifq(corpus, int(fase.split(":")[1]))
        elif fase.startswith("ssimq:"):
            fase_ssimq(corpus, int(fase.split(":")[1]))
        elif fase == "qualidade":
            fase_qualidade(corpus)
        else:
            sys.exit(f"fase desconhecida: {fase}")
        return

    WORK.mkdir(exist_ok=True)
    print("[fase packs…]", file=sys.stderr, flush=True)
    self_run(corpus, "--fase", "packs")
    for q in Q_GRID:
        print(f"[avif q={q}…]", file=sys.stderr, flush=True)
        self_run(corpus, "--fase", f"avifq:{q}")
        self_run(corpus, "--fase", f"ssimq:{q}")
    print("[fase qualidade…]", file=sys.stderr, flush=True)
    self_run(corpus, "--fase", "qualidade")
    montar(corpus)


if __name__ == "__main__":
    main()
