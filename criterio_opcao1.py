#!/usr/bin/env python3
"""Harness do critério de corte da opção1 (README §8) — v1.

Compara NO MESMO corpus, sempre em escala FULL (SSIM cheio ladrilhado
1024² — a reduzida favorece o fóvea, então o critério não usa):

  A) .seu modo fóvea (padrão do produto, sem target_ssim)
  B) .seu uniforme   (pack com target_ssim, ssim_scale="full")

Cortes do critério:
  1. tamanho: fóvea ≥15% MENOR que o uniforme (total do .seu);
  2. SSIM:    médio por imagem EMPATADO (|Δ| ≤ 0,01) em escala full;
  3. OCR:     similaridade (autojunk=False, por+eng) igual ou melhor;
  4. corpus:  ≥20 fotos — senão INCONCLUSIVO.

Uso:
  python3 criterio_opcao1.py <corpus> [--rotulo TEXTO]   # orquestra
  python3 criterio_opcao1.py <corpus> --fase F           # fase interna
      F ∈ {fovea, ssim:fovea, uniform:ALVO, ssim:uniform,
            ocr, montar}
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
from pathlib import Path

from PIL import Image

from seuformato import container
from seuformato.router import AVIF_Q_GRID, _ssim_full_tiled

WORK = Path("_criterio_tmp")
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
TIE = 0.01          # tolerância do empate de SSIM (full)
MARGEM = 0.15       # fóvea precisa ser ≥15% menor
MIN_FOTOS = 20


# ------------------------------------------------------------- utilitários
def save_json(name: str, data) -> None:
    (WORK / name).write_text(json.dumps(data))


def load_json(name: str):
    return json.loads((WORK / name).read_text())


def read_blocks(seu: Path) -> list[dict]:
    raw = seu.read_bytes()
    hlen = struct.unpack("<I", raw[8:12])[0]
    return json.loads(raw[12:12 + hlen].decode())["blocks"]


def imgs_do_corpus(corpus: Path) -> list[Path]:
    return sorted(f for f in corpus.rglob("*")
                  if f.is_file() and f.suffix.lower() in IMG_EXTS)


def ocr(img: Path) -> str:
    """OCR por+eng. Converte p/ PNG sempre: a extensão pode mentir
    (a extração do fóvea grava AVIF com o nome .jpg original)."""
    cache = WORK / "ocr_png"
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(img.read_bytes()).hexdigest()[:16]
    src = cache / f"{img.stem}_{key}.png"
    if not src.exists():
        Image.open(img).convert("RGB").save(src, format="PNG")
    r = subprocess.run(["tesseract", str(src), "stdout", "-l", "por+eng"],
                       capture_output=True, text=True, timeout=60)
    return " ".join(r.stdout.split())


def extrair_arm(seu: Path, arm: Path) -> dict:
    """Extrai as imagens do .seu p/ o braço e devolve {path: info}."""
    shutil.rmtree(arm, ignore_errors=True)
    imgs = {}
    for b in read_blocks(seu):
        if b["ext"] in IMG_EXTS:
            container.extract(str(seu), b["path"], arm / b["path"])
            imgs[b["path"]] = {"csize": b["csize"], "codec": b["codec"],
                               "meta": b.get("meta", {})}
    return imgs


# ----------------------------------------------------------------- fases
def fase_fovea(corpus: Path) -> None:
    out = WORK / "out"
    out.mkdir(parents=True, exist_ok=True)
    seu = out / "fovea.seu"
    print(f"[fovea] pack {corpus} -> {seu}", file=sys.stderr, flush=True)
    container.pack(corpus, seu, mode="fovea")
    imgs = extrair_arm(seu, WORK / "arms" / "fovea")
    save_json("fovea.json", {"seu_size": seu.stat().st_size, "imgs": imgs})
    print(f"[fovea] {seu.stat().st_size} B, {len(imgs)} imagens",
          file=sys.stderr, flush=True)


def fase_uniform(corpus: Path, target: float) -> None:
    out = WORK / "out"
    out.mkdir(parents=True, exist_ok=True)
    seu = out / "uniform.seu"
    print(f"[uniform] pack target={target} full -> {seu}",
          file=sys.stderr, flush=True)
    container.pack(corpus, seu, mode="fovea",
                   target_ssim=target, ssim_scale="full")
    imgs = extrair_arm(seu, WORK / "arms" / "uniform")
    # auditoria: escala gravada tem de ser "full" em toda imagem reencodada
    escamas = {i["meta"].get("ssim_scale") for i in imgs.values()
               if "ssim" in i["meta"]}
    if escamas - {"full", None}:
        print(f"[uniform] AVISO: escalas inesperadas {escamas}",
              file=sys.stderr, flush=True)
    save_json("uniform.json", {"target": target,
                               "seu_size": seu.stat().st_size,
                               "imgs": imgs})
    print(f"[uniform] {seu.stat().st_size} B, {len(imgs)} imagens",
          file=sys.stderr, flush=True)


def fase_ssim(corpus: Path, arm: str) -> None:
    """SSIM por imagem em ESCALA FULL (cheio ladrilhado) orig vs extraído."""
    alvo = WORK / "arms" / arm
    out = {}
    for im in imgs_do_corpus(corpus):
        cand = alvo / im.relative_to(corpus)
        a, b = Image.open(im), Image.open(cand)
        out[im.relative_to(corpus).as_posix()] = round(
            _ssim_full_tiled(a, b), 6)
    save_json(f"ssim_{arm}.json", out)
    print(f"[ssim:{arm}] {len(out)} imagens, "
          f"média {statistics.mean(out.values()):.4f}",
          file=sys.stderr, flush=True)


def fase_ocr(corpus: Path) -> None:
    """Similaridade OCR vs original (autojunk=False) p/ os dois braços."""
    out = {}
    for im in imgs_do_corpus(corpus):
        rel = im.relative_to(corpus).as_posix()
        ref = ocr(im)
        if len(ref) < 20:
            out[rel] = {"ref_len": len(ref), "rf": None, "ru": None}
            continue
        rf = difflib.SequenceMatcher(
            None, ref, ocr(WORK / "arms" / "fovea" / rel),
            autojunk=False).ratio()
        ru = difflib.SequenceMatcher(
            None, ref, ocr(WORK / "arms" / "uniform" / rel),
            autojunk=False).ratio()
        out[rel] = {"ref_len": len(ref), "rf": rf, "ru": ru}
    save_json("ocr.json", out)
    ok = [r for r in out.values() if r["rf"] is not None]
    if ok:
        print(f"[ocr] {len(ok)} imagens com texto — "
              f"fovea {statistics.mean(r['rf'] for r in ok):.1%} vs "
              f"uniforme {statistics.mean(r['ru'] for r in ok):.1%}",
              file=sys.stderr, flush=True)
    else:
        print("[ocr] nenhuma imagem com texto suficiente",
              file=sys.stderr, flush=True)


# --------------------------------------------------------------- montagem
def montar(corpus: Path, rotulo: str) -> None:
    fov = load_json("fovea.json")
    uni = load_json("uniform.json")
    ss_f = load_json("ssim_fovea.json")
    ss_u = load_json("ssim_uniform.json")
    try:
        ocrj = load_json("ocr.json")
    except FileNotFoundError:
        ocrj = {}

    n_fotos = len(imgs_do_corpus(corpus))
    mean_sf = statistics.mean(ss_f.values())
    mean_su = statistics.mean(ss_u.values())
    delta = mean_su - mean_sf

    # piso da grade: se o uniforme está no pior q e ainda assim passa,
    # não há como reempatar p/ baixo — o empate é impossível neste corpus
    q_min = min(AVIF_Q_GRID)
    no_piso = sum(1 for i in uni["imgs"].values()
                  if i["meta"].get("avif_q") == q_min)
    frac_piso = no_piso / max(1, len(uni["imgs"]))
    piso_flag = frac_piso >= 0.8

    sz_f, sz_u = fov["seu_size"], uni["seu_size"]
    reducao = 1 - sz_f / sz_u if sz_u else 0.0

    lojas_f = sum(1 for i in fov["imgs"].values() if i["codec"] == "store")
    lojas_u = sum(1 for i in uni["imgs"].values() if i["codec"] == "store")
    erros_f = sum(1 for i in fov["imgs"].values()
                  if "fovea_error" in i["meta"])
    erros_u = sum(1 for i in uni["imgs"].values()
                  if "uniform_error" in i["meta"])

    linhas_ocr = [r for r in ocrj.values() if r["rf"] is not None]
    if linhas_ocr:
        mean_rf = statistics.mean(r["rf"] for r in linhas_ocr)
        mean_ru = statistics.mean(r["ru"] for r in linhas_ocr)
        ocr_txt = f"{mean_rf:.1%} vs {mean_ru:.1%}"
        ok_ocr = mean_rf >= mean_ru
        ocr_ver = "OK" if ok_ocr else "FALHA"
    else:
        mean_rf = mean_ru = None
        ocr_txt, ok_ocr, ocr_ver = "sem texto suficiente", False, "INCONCLUSIVO"

    # cortes
    ok_corpus = n_fotos >= MIN_FOTOS
    ok_tam = reducao >= MARGEM
    ok_ssim = abs(delta) <= TIE

    if not ok_corpus:
        veredito = "INCONCLUSIVO (corpus < 20 fotos)"
    elif ok_tam and ok_ssim and ok_ocr:
        veredito = "PASS — fóvea pode permanecer no produto"
    else:
        falhas = []
        if not ok_tam:
            falhas.append("tamanho")
        if not ok_ssim:
            falhas.append("SSIM")
        if not ok_ocr:
            falhas.append("OCR")
        veredito = f"FAIL — cortes reprovados: {', '.join(falhas)}"

    L = ["# Critério de corte — opção1 (README §8)\n"]
    L.append(f"**Rótulo:** {rotulo}  ")
    L.append(f"**Corpus:** {n_fotos} fotos em `{corpus}` "
             f"({'≥20 OK' if ok_corpus else f'< {MIN_FOTOS} — INCONCLUSIVO'})  ")
    L.append(f"**Escala do SSIM:** FULL (cheio ladrilhado 1024²)  ")
    L.append(f"**Alvo do uniforme:** `{uni['target']}` "
             f"(1ª tentativa; empate medido abaixo)\n")
    L.append("## Cortes\n")
    L.append("| # | Corte | Exigência | Resultado | Veredito |")
    L.append("|---|---|---|---|---|")
    L.append(f"| 1 | tamanho (.seu inteiro) | fóvea ≥15% menor | "
             f"fóvea {sz_f/1024:.0f} KB vs uniforme {sz_u/1024:.0f} KB "
             f"(**{reducao:+.1%}**) | {'OK' if ok_tam else 'FALHA'} |")
    L.append(f"| 2 | SSIM médio por imagem (full) | empate |Δ| ≤ {TIE} | "
             f"fóvea {mean_sf:.4f} vs uniforme {mean_su:.4f} "
             f"(Δ {delta:+.4f}) | {'OK' if ok_ssim else 'FALHA'} |")
    L.append(f"| 3 | OCR (autojunk=False) | fóvea ≥ uniforme | "
             f"{ocr_txt} | {ocr_ver} |")
    L.append(f"| 4 | corpus | ≥ {MIN_FOTOS} fotos | {n_fotos} | "
             f"{'OK' if ok_corpus else 'FALHA'} |\n")
    L.append(f"**VEREDITO: {veredito}**\n")
    L.append(f"Observações de braço: store por fallback — fóvea {lojas_f}, "
             f"uniforme {lojas_u}; erros de encode — fóvea {erros_f}, "
             f"uniforme {erros_u}; uniforme no piso da grade (q{q_min}) — "
             f"{no_piso}/{len(uni['imgs'])} imagens"
             + ("; **empate impossível p/ baixo: nem o pior q chega perto "
                "do fóvea**" if piso_flag and delta > TIE else "") + ".\n")

    L.append("## SSIM por imagem (escala full)\n")
    L.append("| Imagem | fóvea | uniforme | Δ |")
    L.append("|---|---|---|---|")
    for rel in sorted(ss_f):
        a, b = ss_f[rel], ss_u.get(rel, float("nan"))
        L.append(f"| {rel} | {a:.4f} | {b:.4f} | {b-a:+.4f} |")
    L.append(f"| **média** | **{mean_sf:.4f}** | **{mean_su:.4f}** | "
             f"**{delta:+.4f}** |\n")

    if ocrj:
        L.append("## OCR por imagem (similaridade vs original)\n")
        L.append("| Imagem | ref (chars) | fóvea | uniforme |")
        L.append("|---|---|---|---|")
        for rel in sorted(ocrj):
            r = ocrj[rel]
            if r["rf"] is None:
                L.append(f"| {rel} | {r['ref_len']} | — | — |")
            else:
                L.append(f"| {rel} | {r['ref_len']} | {r['rf']:.1%} | "
                         f"{r['ru']:.1%} |")
        if mean_rf is not None:
            L.append(f"| **média** | — | **{mean_rf:.1%}** | "
                     f"**{mean_ru:.1%}** |\n")

    L.append("## Tamanhos por imagem (payload do bloco)\n")
    L.append("| Imagem | fóvea | codec_f | uniforme | codec_u |")
    L.append("|---|---|---|---|---|")
    for rel in sorted(fov["imgs"]):
        i_f = fov["imgs"][rel]
        i_u = uni["imgs"].get(rel, {})
        L.append(f"| {rel} | {i_f['csize']/1024:.1f} KB | {i_f['codec']} | "
                 f"{i_u.get('csize', 0)/1024:.1f} KB | "
                 f"{i_u.get('codec', '—')} |")
    L.append(f"| **total .seu** | **{sz_f/1024:.0f} KB** | — | "
             f"**{sz_u/1024:.0f} KB** | — |")

    txt = "\n".join(L)
    Path("criterio_resultado.md").write_text(txt)
    print(txt)


# ----------------------------------------------------------- orquestração
def self_run(corpus: Path, fase: str) -> None:
    subprocess.run([sys.executable, str(Path(__file__).resolve()),
                    str(corpus), "--fase", fase], check=True)


def main() -> None:
    corpus = Path(sys.argv[1]).resolve()
    rotulo = "sem rótulo"
    if "--rotulo" in sys.argv:
        rotulo = sys.argv[sys.argv.index("--rotulo") + 1]

    if "--fase" in sys.argv:
        fase = sys.argv[sys.argv.index("--fase") + 1]
        WORK.mkdir(exist_ok=True)
        if fase == "fovea":
            fase_fovea(corpus)
        elif fase.startswith("ssim:"):
            fase_ssim(corpus, fase.split(":", 1)[1])
        elif fase.startswith("uniform:"):
            fase_uniform(corpus, float(fase.split(":", 1)[1]))
        elif fase == "ocr":
            fase_ocr(corpus)
        elif fase == "montar":
            montar(corpus, rotulo)
        else:
            sys.exit(f"fase desconhecida: {fase}")
        return

    # orquestração completa (roda de novo do zero)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(exist_ok=True)

    self_run(corpus, "fovea")
    self_run(corpus, "ssim:fovea")
    alvo = statistics.mean(
        load_json("ssim_fovea.json").values())
    alvo = round(alvo, 4)

    self_run(corpus, f"uniform:{alvo}")
    self_run(corpus, "ssim:uniform")
    media_u = statistics.mean(load_json("ssim_uniform.json").values())
    correcao = None
    # piso da grade: se o uniforme já está no pior q, rebaixar o alvo
    # não muda nada — correção seria inútil (corpus plano demais p/ AVIF)
    q_min = min(AVIF_Q_GRID)
    uni_json = load_json("uniform.json")
    no_piso = sum(1 for i in uni_json["imgs"].values()
                  if i["meta"].get("avif_q") == q_min)
    frac_piso = no_piso / max(1, len(uni_json["imgs"]))
    if media_u - alvo > TIE and frac_piso >= 0.8:
        print(f"[aviso] uniforme no piso da grade (q{q_min}) em "
              f"{no_piso}/{len(uni_json['imgs'])} imagens — empate "
              f"impossível p/ baixo; correção pulada",
              file=sys.stderr, flush=True)
        rotulo += " (uniforme no piso da grade — empate impossível)"
    elif media_u - alvo > TIE:
        # uniforme ficou MELHOR que o fóvea (grade passou do alvo) —
        # rebaixa o alvo p/ reempatar, senão o corte de tamanho seria
        # injusto p/ o fóvea
        correcao = round(max(0.5, min(0.999, 2 * alvo - media_u)), 4)
        print(f"[correção] uniforme {media_u:.4f} > alvo {alvo} + {TIE} — "
              f"repetindo com target={correcao}", file=sys.stderr, flush=True)
        self_run(corpus, f"uniform:{correcao}")
        self_run(corpus, "ssim:uniform")

    self_run(corpus, "ocr")
    if correcao is not None:
        rotulo += f" (alvo corrigido {alvo}→{correcao})"
    montar(corpus, rotulo)


if __name__ == "__main__":
    main()
