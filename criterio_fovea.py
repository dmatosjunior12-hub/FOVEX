#!/usr/bin/env python3
"""Critério de corte do modo fovea (README §8), por imagem.

Para cada foto: fovea_image() → SSIM_full(orig, fovea) = alvo; depois o
MENOR q do AVIF uniforme com SSIM_full(orig, uniforme) ≥ alvo (busca
binária; mesma escala `full` ladrilhada do pack). OCR de cada saída com
autojunk=False, contra o texto-verdade (NN.txt, se existir) ou contra o
OCR do original.

Veredito (todos obrigatórios):
  n ≥ 20 | Σ fovea ≤ 0,85 · Σ uniforme | OCR médio fovea ≥ OCR médio
  uniforme | corpus sem marcador SINTETICO.

Uso: python3 criterio_fovea.py <corpus> [saida.md] [--workers N]
Cada imagem roda em subprocesso próprio (pico do encoder AVIF).
"""
from __future__ import annotations

import difflib
import io
import json
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

IMG = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
LIMIAR = 0.15


def _norm(t: str) -> str:
    return " ".join(t.split())


def _ocr(img: Image.Image) -> str:
    from seuformato import ocr
    b = io.BytesIO()
    img.convert("RGB").save(b, format="PNG")
    return _norm(ocr.ocr_image(b.getvalue()))


def _ratio(ref: str, hyp: str) -> float:
    return difflib.SequenceMatcher(None, ref, hyp, autojunk=False).ratio()


def um(path: Path) -> dict:
    from seuformato import router
    data = path.read_bytes()
    orig = Image.open(io.BytesIO(data))
    orig.load()
    exif = orig.info.get("exif", b"")
    fb, codec, _ = router.fovea_image(data)
    fimg = Image.open(io.BytesIO(fb))
    fimg.load()
    alvo = router._ssim_full_tiled(orig, fimg)

    cache: dict[int, tuple[int, float, Image.Image]] = {}

    def tenta(q: int):
        if q not in cache:
            ub = router._avif(orig, q, exif)
            ui = Image.open(io.BytesIO(ub))
            ui.load()
            cache[q] = (len(ub), router._ssim_full_tiled(orig, ui), ui)
        return cache[q]

    lo, hi, melhor = 1, 95, None
    while lo <= hi:
        m = (lo + hi) // 2
        sz, s, _ = tenta(m)
        if s >= alvo:
            melhor, hi = m, m - 1
        else:
            lo = m + 1
    atingiu = melhor is not None
    q = melhor if atingiu else 95
    usz, ussim, uimg = tenta(q)

    sidecar = path.with_suffix(".txt")
    if sidecar.exists():
        ref, ref_tipo = _norm(sidecar.read_text(encoding="utf-8")), "verdade"
    else:
        ref, ref_tipo = _ocr(orig), "ocr_orig"
    return {
        "arq": path.name, "px": list(orig.size), "codec": codec,
        "fovea_b": len(fb), "fovea_ssim": alvo,
        "unif_q": q, "unif_b": usz, "unif_ssim": ussim, "atingiu": atingiu,
        "ocr_orig": _ratio(ref, _ocr(orig)),
        "ocr_fovea": _ratio(ref, _ocr(fimg)),
        "ocr_unif": _ratio(ref, _ocr(uimg)),
        "ref": ref_tipo,
    }


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--um":
        print(json.dumps(um(Path(sys.argv[2]))))
        return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    corpus = Path(args[0])
    saida = Path(args[1]) if len(args) > 1 else Path("criterio_fovea_resultado.md")
    workers = 2
    if "--workers" in sys.argv:
        workers = int(sys.argv[sys.argv.index("--workers") + 1])
    imgs = sorted(p for p in corpus.iterdir() if p.suffix.lower() in IMG)
    sintetico = (corpus / "SINTETICO").exists()

    def job(p: Path) -> dict:
        r = subprocess.run([sys.executable, __file__, "--um", str(p), "x"],
                           capture_output=True, text=True,
                           env={**__import__("os").environ,
                                "PYTHONPATH": str(Path(__file__).parent)})
        if r.returncode:
            return {"arq": p.name, "erro": r.stderr.strip()[-300:]}
        res = json.loads(r.stdout)
        print(f"  {p.name}: fovea {res['fovea_b']} B  unif q{res['unif_q']} "
              f"{res['unif_b']} B", flush=True)
        return res

    with ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(job, imgs))
    ok = [r for r in rows if "erro" not in r]
    n = len(ok)
    sf = sum(r["fovea_b"] for r in ok)
    su = sum(r["unif_b"] for r in ok)
    red = 1 - sf / su if su else float("nan")
    of = statistics.mean(r["ocr_fovea"] for r in ok)
    ou = statistics.mean(r["ocr_unif"] for r in ok)
    oo = statistics.mean(r["ocr_orig"] for r in ok)
    pior = sum(1 for r in ok if r["fovea_b"] > r["unif_b"])
    nat = sum(1 for r in ok if not r["atingiu"])
    cond = {
        f"n ≥ 20 (n={n})": n >= 20,
        f"fovea ≥15% menor (Σ: {red:+.1%})": red >= LIMIAR,
        f"OCR fovea ≥ uniforme ({of:.4f} vs {ou:.4f})": of >= ou,
        "corpus real (sem SINTETICO)": not sintetico,
    }
    passa = all(cond.values())
    if sintetico:
        veredito = "NÃO-DECISIVO (corpus sintético)"
    elif n < 20:
        veredito = "INCONCLUSIVO (n<20)"
    else:
        veredito = "APROVADO — fovea fica" if passa else "REPROVADO — fovea sai do produto"
    L = [f"# Critério §8 — fovea vs AVIF uniforme (SSIM `full` por imagem)\n",
         f"**Veredito: {veredito}**\n",
         "| condição | ok |", "|---|---|"]
    L += [f"| {k} | {'✔' if v else '✘'} |" for k, v in cond.items()]
    L += ["", f"Σ fovea {sf:,} B · Σ uniforme {su:,} B · "
              f"fovea pior que uniforme em {pior}/{n} imagens · "
              f"uniforme sem atingir alvo em {nat}/{n} · "
              f"OCR do original {oo:.4f}.", "",
          "| arq | px | fovea B | SSIM fov | q unif | unif B | SSIM unif | OCR fov | OCR unif |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in ok:
        L.append(f"| {r['arq']} | {r['px'][0]}×{r['px'][1]} | {r['fovea_b']:,} | "
                 f"{r['fovea_ssim']:.4f} | {r['unif_q']}{'' if r['atingiu'] else '*'} | "
                 f"{r['unif_b']:,} | {r['unif_ssim']:.4f} | "
                 f"{r['ocr_fovea']:.4f} | {r['ocr_unif']:.4f} |")
    for r in rows:
        if "erro" in r:
            L.append(f"| {r['arq']} | ERRO: {r['erro']} |")
    saida.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:12]))


if __name__ == "__main__":
    main()
