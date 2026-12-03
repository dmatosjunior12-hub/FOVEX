# Benchmark .seuformato — corpus real (v4)

Corpus: **15 arquivos, 4.91 MB** (4 imagens, 2.78 MB em fotos). Arquivos anonimizados. Tempos = mediana de 3.

## Pacotes inteiros

| Formato | Tamanho | % original | Pack | Extract | Íntegro |
|---|---|---|---|---|---|
| .seu fidel | 4.56 MB | 92.9% | 6.90 s | 0.03 s | sim |
| .seu fovea | 2.53 MB | 51.4% | 12.62 s | 0.02 s | íntegro (sha256_out) |
| tar.zst (zstd -19) | 4.20 MB | 85.6% | 1.03 s | 0.01 s | sim |
| 7z (LZMA2 mx=9) | 4.20 MB | 85.6% | 0.31 s | 0.07 s | sim |
| AVIF uniforme q70 + tar.zst(resto) | 3.24 MB | 65.9% | 5.77s só AVIF | — | perda (fotos) + sem perdas (resto) |
| AVIF uniforme q30 (SSIM≈fovea) + tar.zst(resto) | 1.87 MB | 38.0% | — | — | perda (fotos) + sem perdas (resto) |

## A pergunta decisiva: mesma qualidade perceptual

* SSIM médio do **.seu fovea** vs original: **0.9655**
* AVIF uniforme ajustado até empatar: **q30** (SSIM 0.9670)

| Alternativa | Tamanho | vs .seu fovea |
|---|---|---|
| AVIF uniforme q70 + tar.zst(resto) | 3.24 MB | +728 KB (+28.1%) |
| AVIF uniforme q30 (SSIM≈fovea) + tar.zst(resto) | 1.87 MB | -674 KB (-26.1%) |

## SSIM por imagem (original vs processado)

| Imagem | .seu fovea | AVIF q70 | AVIF q ajustado |
|---|---|---|---|
| foto_01.jpg | 0.9745 | 0.9941 | 0.9193 |
| foto_02.jpg | 0.9898 | 0.9935 | 0.9751 |
| foto_03.jpg | 0.9113 | 0.9984 | 0.9866 |
| foto_04.jpg | 0.9864 | 0.9974 | 0.9872 |
| **média** | **0.9655** | **0.9958** | **0.9670** |

## OCR (tesseract por+eng) — similaridade vs OCR do original

| Imagem | Fovea | AVIF q70 |
|---|---|---|
| foto_01.jpg | — | — |
| foto_02.jpg | — | — |
| foto_03.jpg | — | — |
| foto_04.jpg | 93.9% | 97.4% |
| **média** | **93.9%** | **97.4%** |

## Desempenho do pack

* `.seu fovea`: 12.62 s = **0.39 MB/s**
* decomposição: só conversão AVIF das imagens = 5.77 s; só zstd+índice (fidel) = 6.90 s ≈ 0.71 MB/s
* projeção biblioteca de 10 GB (proporção do corpus): **7.3 h** só de pack fovea
