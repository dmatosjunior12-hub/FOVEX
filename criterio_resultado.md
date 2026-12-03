# Critério de corte — opção1 (README §8)

**Rótulo:** ensaio sintético — NÃO decide o critério  
**Corpus:** 24 fotos em `/home/user/_corpus_sintetico` (≥20 OK)  
**Escala do SSIM:** FULL (cheio ladrilhado 1024²)  
**Alvo do uniforme:** `0.7648` (1ª tentativa; empate medido abaixo)

## Cortes

| # | Corte | Exigência | Resultado | Veredito |
|---|---|---|---|---|
| 1 | tamanho (.seu inteiro) | fóvea ≥15% menor | fóvea 1973 KB vs uniforme 819 KB (**-141.0%**) | FALHA |
| 2 | SSIM médio por imagem (full) | empate |Δ| ≤ 0.01 | fóvea 0.8447 vs uniforme 0.9246 (Δ +0.0799) | FALHA |
| 3 | OCR (autojunk=False) | fóvea ≥ uniforme | 98.6% vs 98.5% | OK |
| 4 | corpus | ≥ 20 fotos | 24 | OK |

**VEREDITO: FAIL — cortes reprovados: tamanho, SSIM**

Observações de braço: store por fallback — fóvea 0, uniforme 0; erros de encode — fóvea 0, uniforme 0; uniforme no piso da grade (q1) — 24/24 imagens; **empate impossível p/ baixo: nem o pior q chega perto do fóvea**.

## SSIM por imagem (escala full)

| Imagem | fóvea | uniforme | Δ |
|---|---|---|---|
| doc_01.jpg | 0.8520 | 0.9633 | +0.1113 |
| doc_02.jpg | 0.8303 | 0.9186 | +0.0883 |
| doc_03.jpg | 0.8198 | 0.9028 | +0.0830 |
| doc_04.jpg | 0.8499 | 0.9603 | +0.1104 |
| doc_05.jpg | 0.8736 | 0.9620 | +0.0884 |
| doc_06.jpg | 0.7722 | 0.8822 | +0.1099 |
| doc_07.jpg | 0.8263 | 0.9281 | +0.1018 |
| doc_08.jpg | 0.7888 | 0.8668 | +0.0779 |
| doc_09.jpg | 0.7860 | 0.8623 | +0.0763 |
| doc_10.jpg | 0.8625 | 0.9700 | +0.1074 |
| doc_11.jpg | 0.8622 | 0.9587 | +0.0965 |
| doc_12.jpg | 0.8107 | 0.9001 | +0.0894 |
| doc_13.jpg | 0.8568 | 0.9502 | +0.0934 |
| doc_14.jpg | 0.7816 | 0.8706 | +0.0890 |
| doc_15.jpg | 0.8783 | 0.9571 | +0.0788 |
| doc_16.jpg | 0.8734 | 0.9294 | +0.0560 |
| doc_17.jpg | 0.8575 | 0.9179 | +0.0604 |
| doc_18.jpg | 0.7964 | 0.8611 | +0.0647 |
| doc_19.jpg | 0.8594 | 0.9352 | +0.0758 |
| doc_20.jpg | 0.8879 | 0.9582 | +0.0703 |
| doc_21.jpg | 0.9191 | 0.9760 | +0.0569 |
| doc_22.jpg | 0.8877 | 0.9305 | +0.0428 |
| doc_23.jpg | 0.8685 | 0.9092 | +0.0407 |
| doc_24.jpg | 0.8718 | 0.9190 | +0.0471 |
| **média** | **0.8447** | **0.9246** | **+0.0799** |

## OCR por imagem (similaridade vs original)

| Imagem | ref (chars) | fóvea | uniforme |
|---|---|---|---|
| doc_01.jpg | 916 | 98.2% | 98.9% |
| doc_02.jpg | 850 | 95.2% | 95.2% |
| doc_03.jpg | 840 | 98.3% | 98.0% |
| doc_04.jpg | 906 | 97.7% | 98.5% |
| doc_05.jpg | 858 | 99.5% | 98.7% |
| doc_06.jpg | 867 | 99.1% | 99.0% |
| doc_07.jpg | 925 | 98.5% | 99.0% |
| doc_08.jpg | 836 | 98.9% | 98.7% |
| doc_09.jpg | 735 | 99.5% | 99.2% |
| doc_10.jpg | 846 | 99.9% | 99.8% |
| doc_11.jpg | 868 | 98.7% | 98.7% |
| doc_12.jpg | 858 | 97.7% | 97.7% |
| doc_13.jpg | 856 | 97.5% | 97.7% |
| doc_14.jpg | 847 | 97.6% | 98.6% |
| doc_15.jpg | 884 | 100.0% | 99.1% |
| doc_16.jpg | 841 | 97.6% | 97.9% |
| doc_17.jpg | 733 | 99.6% | 98.7% |
| doc_18.jpg | 834 | 99.8% | 99.3% |
| doc_19.jpg | 834 | 98.2% | 98.8% |
| doc_20.jpg | 734 | 99.2% | 98.8% |
| doc_21.jpg | 916 | 99.0% | 99.0% |
| doc_22.jpg | 887 | 98.2% | 98.9% |
| doc_23.jpg | 866 | 98.8% | 98.7% |
| doc_24.jpg | 843 | 99.2% | 98.1% |
| **média** | — | **98.6%** | **98.5%** |

## Tamanhos por imagem (payload do bloco)

| Imagem | fóvea | codec_f | uniforme | codec_u |
|---|---|---|---|---|
| doc_01.jpg | 49.2 KB | avif | 22.0 KB | avif |
| doc_02.jpg | 52.2 KB | avif | 18.3 KB | avif |
| doc_03.jpg | 49.9 KB | avif | 18.0 KB | avif |
| doc_04.jpg | 48.9 KB | avif | 22.1 KB | avif |
| doc_05.jpg | 47.4 KB | avif | 18.4 KB | avif |
| doc_06.jpg | 52.0 KB | avif | 20.5 KB | avif |
| doc_07.jpg | 53.9 KB | avif | 21.7 KB | avif |
| doc_08.jpg | 54.2 KB | avif | 18.7 KB | avif |
| doc_09.jpg | 45.8 KB | avif | 17.3 KB | avif |
| doc_10.jpg | 45.9 KB | avif | 21.2 KB | avif |
| doc_11.jpg | 48.3 KB | avif | 19.8 KB | avif |
| doc_12.jpg | 50.1 KB | avif | 17.4 KB | avif |
| doc_13.jpg | 50.3 KB | avif | 17.9 KB | avif |
| doc_14.jpg | 51.0 KB | avif | 18.4 KB | avif |
| doc_15.jpg | 77.6 KB | avif | 28.4 KB | avif |
| doc_16.jpg | 78.7 KB | avif | 24.1 KB | avif |
| doc_17.jpg | 71.5 KB | avif | 24.1 KB | avif |
| doc_18.jpg | 86.4 KB | avif | 26.3 KB | avif |
| doc_19.jpg | 81.3 KB | avif | 28.2 KB | avif |
| doc_20.jpg | 70.1 KB | avif | 26.6 KB | avif |
| doc_21.jpg | 138.6 KB | avif | 40.2 KB | avif |
| doc_22.jpg | 153.0 KB | avif | 41.9 KB | avif |
| doc_23.jpg | 145.2 KB | avif | 39.0 KB | avif |
| doc_24.jpg | 145.3 KB | avif | 40.8 KB | avif |
| **total .seu** | **1973 KB** | — | **819 KB** | — |