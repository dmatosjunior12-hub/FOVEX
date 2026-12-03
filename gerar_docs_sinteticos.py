#!/usr/bin/env python3
"""Gera "fotos" sintéticas de documentos para ENSAIAR o harness do
critério §8 (criterio_fovea.py). NÃO substitui fotos reais: a decisão
de produto exige corpus real. Grava um marcador SINTETICO na pasta.

Uso: python3 gerar_docs_sinteticos.py <pasta_saida> [N=24] [seed=1]
Cada imagem NN.jpg vem com NN.txt = texto-verdade (para OCR).
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
FRASES = [
    "O locatário obriga-se a pagar o aluguel até o dia cinco de cada mês",
    "Recebi de Maria da Silva a quantia de cento e vinte reais",
    "Nota fiscal de serviços emitida em Itacoatiara Amazonas",
    "Declaro para os devidos fins que o documento acima é verdadeiro",
    "Total geral dos produtos e serviços conforme tabela abaixo",
    "A rescisão do contrato exige aviso prévio de trinta dias corridos",
    "Pagamento efetuado mediante transferência bancária identificada",
    "Valor unitário multiplicado pela quantidade de itens entregues",
    "Este recibo é válido somente com a assinatura do responsável",
    "Taxa de condomínio referente ao mês de novembro de dois mil e vinte e seis",
]
W, H = 2000, 2800


def doc(rng: random.Random) -> tuple[Image.Image, str]:
    pag = Image.new("L", (W, H), 238)
    d = ImageDraw.Draw(pag)
    font_path = rng.choice(FONTS)
    tam = rng.choice([30, 36, 42])
    f = ImageFont.truetype(font_path, tam)
    fb = ImageFont.truetype(font_path, tam + 18)
    linhas = []
    y = 160
    titulo = rng.choice(["RECIBO", "CONTRATO DE LOCAÇÃO", "NOTA FISCAL", "DECLARAÇÃO"])
    d.text((140, y), titulo, font=fb, fill=20)
    linhas.append(titulo)
    y += 140
    while y < H - 260:
        t = rng.choice(FRASES) + f" n. {rng.randint(100, 99999)}"
        d.text((140, y), t, font=f, fill=rng.choice([15, 25, 40]))
        linhas.append(t)
        y += int(tam * 1.9)
        if rng.random() < 0.12:
            y += tam
    return pag, "\n".join(linhas)


def foto(pag: Image.Image, rng: random.Random) -> Image.Image:
    np_rng = np.random.default_rng(rng.randint(0, 2**31))
    a = np.asarray(pag, dtype=np.float32)
    a += np_rng.normal(0, 4.0, a.shape)               # textura do papel
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    ang = rng.uniform(0, 6.28)
    grad = 1 + rng.uniform(0.08, 0.25) * (np.cos(ang) * xx / W + np.sin(ang) * yy / H - 0.3)
    a *= grad                                          # luz desigual
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).convert("RGB")
    im = im.rotate(rng.uniform(-2.5, 2.5), resample=Image.BICUBIC, expand=False,
                   fillcolor=(70, 55, 40))             # leve rotação + mesa
    k = rng.uniform(0.1, 0.6)
    im = im.filter(ImageFilter.GaussianBlur(k))        # desfoque de câmera
    b = np.asarray(im, dtype=np.float32)
    b += np_rng.normal(0, 3.0, b.shape)                # ruído de sensor
    return Image.fromarray(np.clip(b, 0, 255).astype(np.uint8))


def main() -> None:
    out = Path(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 24
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    for i in range(1, n + 1):
        pag, txt = doc(rng)
        foto(pag, rng).save(out / f"{i:02d}.jpg", quality=92)
        (out / f"{i:02d}.txt").write_text(txt, encoding="utf-8")
    (out / "SINTETICO").write_text("corpus sintético: ensaio do harness, "
                                   "NÃO decisivo\n")
    print(f"{n} docs em {out}")


if __name__ == "__main__":
    main()
