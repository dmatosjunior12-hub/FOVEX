#!/usr/bin/env python3
"""Ensaio do harness do critério: gera ~24 'fotos de documentos' sintéticas.

NÃO serve para decidir (o critério do README §8 exige fotos REAIS de
documentos) — só exercita o pipeline completo (pack fovea vs uniforme,
SSIM em escala full, OCR sem autojunk) antes de as fotos chegarem.

Uso:  python3 gerar_corpus_sintetico.py [destino=_corpus_sintetico]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

random.seed(20261128)
np.random.seed(20261128)

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
REG = FONT_DIR / "DejaVuSans.ttf"
BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"

TITULOS = [
    "EDITAL Nº 01/2026 - PROCESSO SELETIVO",
    "RECIBO DE PAGAMENTO",
    "DECLARAÇÃO DE VÍNCULO",
    "CONTRATO DE PRESTAÇÃO DE SERVIÇOS",
    "AVISO DE ASSEMBLEIA GERAL",
    "REQUERIMENTO DE MATRÍCULA",
    "TERMO DE RESPONSABILIDADE",
    "COMPROVANTE DE INSCRIÇÃO",
    "CIRCULAR INTERNA",
    "PEDIDO DE REVISÃO",
    "AUTORIZAÇÃO DE USO DE IMAGEM",
    "CONSTATAÇÃO DE INSPEÇÃO",
]

FRASES = [
    "O prazo para interposição de recursos será de cinco dias úteis, contados da data da publicação.",
    "Este documento possui validade de noventa dias a contar da data de sua emissão.",
    "O comparecimento do responsável é obrigatório para a assinatura do termo.",
    "Os valores expressos neste recibo correspondem ao total recebido no mês corrente.",
    "A falta de entrega dos documentos implicará o desinteresse no processo seletivo.",
    "Fica vedada a cessão ou transferência dos direitos aqui previstos a terceiros.",
    "O pagamento será realizado por meio de depósito em conta bancária indicada.",
    "As informações prestadas neste formulário têm caráter de declaração formal.",
    "A empresa respeita os prazos estabelecidos no contrato e nas normas aplicáveis.",
    "Todo e qualquer alteração deverá ser comunicada por escrito ao departamento responsável.",
    "Os custos de deslocamento correrão por conta exclusiva do participante.",
    "A sessão pública será realizada na sede da instituição, às nove horas.",
    "O interessado deverá apresentar documento oficial com foto em cópia legível.",
    "Este termo é assinado em duas vias de igual teor e forma, uma para cada parte.",
    "A confirmação da vaga depende da verificação da documentação original.",
    "Os dados pessoais serão tratados conforme a legislação vigente de proteção.",
    "A prorrogação do prazo somente ocorrerá em caso de força maior comprovada.",
    "O resultado final será divulgado no quadro de avisos e no sítio eletrônico.",
    "Nenhuma taxa será cobrada pela participação nesta etapa do certame.",
    "O requerente declara estar ciente de todas as condições descritas neste aviso.",
    "A guarda dos documentos de arquivo ficará a cargo do setor administrativo.",
    "É dispensada a exigência de certidão negativa para os candidatos aprovados.",
    "O horário de funcionamento deste setor é das sete às quatorze horas.",
    "As dúvidas poderão ser esclarecidas pelo telefone institucional em dias úteis.",
    "A validade da proposta se manterá por sessenta dias corridos.",
    "O contrato entrará em vigor na data da assinatura pela última parte.",
    "A suspensão do processo somente será decretada por decisão motivada.",
    "Os custos com tributos ficam a cargo do prestador de serviços.",
    "O participante poderá requerer a revisão do julgamento no prazo legal.",
    "A entrega do relatório final está prevista para o último dia do mês.",
    "Este aviso revoga as comunicações anteriores sobre o mesmo assunto.",
    "A instituição reserva-se o direito de modificar o cronograma mediante aviso.",
    "Os anexos relacionados fazem parte integrante deste documento para todos os fins.",
    "A conferência dos dados será realizada em até três dias úteis após o protocolo.",
    "O setor responsável emitirá resposta formal no prazo estabelecido em regimento.",
    "Qualquer divergência entre as vias deverá ser comunicada antes da assinatura.",
]

ITENS = [
    "Apresentação da pauta do dia",
    "Leitura da ata anterior",
    "Prestação de contas do trimestre",
    "Proposta de emenda ao regulamento",
    "Eleição do novo diretório",
    "Definição da data da próxima reunião",
]


def quebrar(d: ImageDraw.ImageDraw, texto: str, font, max_w: float) -> list[str]:
    palavras = texto.split()
    linhas, atual = [], ""
    for p in palavras:
        t = f"{atual} {p}".strip()
        if d.textlength(t, font=font) <= max_w:
            atual = t
        else:
            if atual:
                linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    return linhas


def render_pagina(W: int, H: int, rnd: random.Random) -> Image.Image:
    im = Image.new("RGB", (W, H), (252, 250, 245))
    # textura sutil de papel
    arr = np.asarray(im).astype(np.int16)
    arr += np.random.normal(0, 2.5, arr.shape).astype(np.int16)
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)

    m = int(W * 0.09)
    max_w = W - 2 * m
    y = m

    titulo = rnd.choice(TITULOS)
    f_title = ImageFont.truetype(str(BOLD), int(W * 0.042))
    f_head = ImageFont.truetype(str(BOLD), int(W * 0.030))
    f_body = ImageFont.truetype(str(REG), int(W * 0.026))
    f_small = ImageFont.truetype(str(REG), int(W * 0.022))

    # faixa de cabeçalho (a cada 3ª página)
    if rnd.random() < 0.4:
        faixa_h = int(W * 0.10)
        cor = rnd.choice([(225, 234, 244), (244, 236, 220), (228, 240, 228)])
        d.rectangle([0, 0, W, faixa_h + m // 2], fill=cor)
        d.text((W / 2, m // 2), titulo, font=f_title, fill=(25, 25, 40),
               anchor="mt")
        y = faixa_h + m // 2 + int(W * 0.04)
    else:
        d.text((W / 2, y), titulo, font=f_title, fill=(20, 20, 30),
               anchor="mt")
        y += int(W * 0.075)
        d.line([(m, y), (W - m, y)], fill=(70, 70, 90), width=2)
        y += int(W * 0.035)

    frases = rnd.sample(FRASES, k=rnd.randint(9, 13))
    modo = rnd.choice(["paragrafos", "itens", "tabela"])

    if modo == "itens":
        d.text((m, y), "Itens da pauta:", font=f_head, fill=(10, 10, 20))
        y += int(W * 0.045)
        for i, item in enumerate(ITENS[: rnd.randint(4, 6)], 1):
            for linha in quebrar(d, f"{i}. {item}", f_body, max_w - 10):
                d.text((m + 10, y), linha, font=f_body, fill=(15, 15, 25))
                y += int(W * 0.038)
            y += int(W * 0.008)
        y += int(W * 0.02)

    elif modo == "tabela":
        d.text((m, y), "Quadro de valores:", font=f_head, fill=(10, 10, 20))
        y += int(W * 0.045)
        col = [m, m + int(max_w * 0.16), m + int(max_w * 0.74), m + max_w]
        alt = int(W * 0.045)
        cab = ["Item", "Descrição", "Valor"]
        for r in range(4):
            d.rectangle([col[0], y, col[2], y + alt],
                        outline=(40, 40, 60), width=1)
            for c in range(3):
                d.line([(col[c + 1], y), (col[c + 1], y + alt)],
                       fill=(40, 40, 60), width=1)
                if r == 0:
                    txt = cab[c]
                elif c == 0:
                    txt = f"{r:02d}"
                elif c == 1:
                    txt = ITENS[(r - 1) % len(ITENS)]
                else:
                    txt = f"R$ {rnd.randint(10, 990)},{rnd.randint(10, 99):02d}"
                d.text((col[c] + 6, y + 6), txt, font=f_small,
                       fill=(15, 15, 25))
            y += alt
        y += int(W * 0.03)

    for frase in frases:
        if y > H - m * 3:
            break
        for linha in quebrar(d, frase, f_body, max_w):
            if y > H - m * 3:
                break
            d.text((m, y), linha, font=f_body, fill=(15, 15, 25))
            y += int(W * 0.038)
        y += int(W * 0.014)

    # rodapé: data + assinatura
    y = max(y + int(W * 0.03), H - m * 2.6)
    d.text((m, y), "_______ de ______________ de 2026.",
           font=f_small, fill=(30, 30, 40))
    y += int(W * 0.05)
    # rubrica (senóide)
    pts = [(m + i, y + int(6 * np.sin(i / 9.0)))
           for i in range(int(W * 0.35))]
    d.line(pts, fill=(30, 30, 90), width=2)
    d.line([(m, y + 14), (m + int(W * 0.35), y + 14)],
           fill=(60, 60, 80), width=1)
    d.text((m, y + 20), "Assinatura do responsável", font=f_small,
           fill=(60, 60, 80))
    return im


def foto_sim(im: Image.Image, rnd: random.Random) -> Image.Image:
    """Simula foto de documento: rotação, iluminação, ruído, desfoque, JPEG."""
    ang = rnd.uniform(-1.2, 1.2)
    im = im.rotate(ang, resample=Image.BICUBIC, expand=True,
                   fillcolor=(250, 248, 243))
    if rnd.random() < 0.6:
        im = im.filter(ImageFilter.GaussianBlur(rnd.uniform(0.3, 0.8)))
    arr = np.asarray(im).astype(np.float32)
    h, w, _ = arr.shape
    gx = np.linspace(rnd.uniform(0.96, 1.04), rnd.uniform(0.96, 1.04), w)
    gy = np.linspace(rnd.uniform(0.97, 1.03), rnd.uniform(0.97, 1.03), h)
    arr *= (gx[None, :] * gy[:, None])[:, :, None]
    arr += np.random.normal(0, rnd.uniform(2.0, 5.5), arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def main() -> None:
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("_corpus_sintetico")
    dest.mkdir(parents=True, exist_ok=True)
    # 14 A4@150dpi, 6 A4@200dpi, 4 A4@300dpi (cobre ladrilhos >1024 e >2048)
    tamanhos = ([(1240, 1754)] * 14 + [(1654, 2339)] * 6 +
                [(2480, 3508)] * 4)
    rnd = random.Random(7)
    for i, (W, H) in enumerate(tamanhos, 1):
        im = render_pagina(W, H, rnd)
        im = foto_sim(im, rnd)
        q = rnd.randint(68, 95)
        p = dest / f"doc_{i:02d}.jpg"
        im.save(p, format="JPEG", quality=q)
        print(f"{p.name}  {im.size[0]}x{im.size[1]}  q{q}  "
              f"{p.stat().st_size // 1024} KB")
    print(f"\n{len(tamanhos)} documentos em {dest}/ "
          "(ensaio — NÃO decide o critério)")


if __name__ == "__main__":
    main()
