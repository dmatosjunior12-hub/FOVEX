# .seuformato — POC do Contêiner Inteligente em 3 Camadas (v1.19)

Protótipo executável da arquitetura **Fóvea Digital (#3) + Arquivos Vivos (#4)**:
compressão seletiva por "Roteador de Atenção" e pacote transformado em banco de
dados pesquisável (FTS5 + sqlite-vec + grafo), sem nunca reinventar a roda.

> **Nota de ambiente:** este POC foi implementado em **Python** porque o sandbox
> não tinha toolchain Rust — e a própria sua arquitetura manda usar Python "apenas
> para testar algoritmos". A porta de produção é **Rust (core) + Tauri v2 (UI)**,
> conforme o comparativo do seu documento; o contrato de interface de cada módulo
> abaixo já está desenhado para isso (ver roadmap).

---

## 1. Como rodar

```bash
pip install -r seuformato/requirements.txt

# demonstração completa (gera amostra, compacta nos 2 modos, busca, grafo, extrai)
python3 -m seuformato.demo .

# ou comando a comando
python3 -m seuformato pack   <pasta> <saida.seu> --mode fidel|fovea
python3 -m seuformato peek   <saida.seu>          # inspeciona SEM descompactar
python3 -m seuformato search <saida.seu> "comprovante pagamento"
python3 -m seuformato search <saida.seu> "pagamento do carro" --semantic
python3 -m seuformato timeline <saida.seu>
python3 -m seuformato graph  <saida.seu>
python3 -m seuformato extract <saida.seu> documentos/recibo_pagamento.txt -o ./recibo.txt

# autenticação opcional de header+índice (HMAC-SHA256 / PBKDF2)
python3 -m seuformato pack <pasta> prot.seu --passphrase "segredo"
python3 -m seuformato peek prot.seu --passphrase "segredo"   # ou SEUFMT_PASSPHRASE
```

## 2. Layout físico do arquivo (o Contêiner)

```
┌──────────────────────────────────────────────────────────────┐
│ MAGIC "SEUFMT\x01\x00" │ u32 header_len │ HEADER JSON        │  ← Cérebro
│ u32 index_len │ INDEX SQLite (files+FTS5+edges+embeddings)   │  ← primeiros KB
├──────────────────────────────────────────────────────────────┤
│ BLOCO 1 (zstd|store|avif|jpeg) │ BLOCO 2 │ … │ BLOCO N       │  ← Corpo
│ cada arquivo = 1 bloco independente, offset relativo no JSON │
└──────────────────────────────────────────────────────────────┘
```

* **Header JSON** — modo, data, totais e a tabela de blocos
  (`path, off, csize, usize, codec, sha256, sha256_out, meta, proc_ms`).
* **Índice SQLite embutido** — lido isoladamente: `peek`/`search` tocam só os
  primeiros KB–MB do pacote, nunca os blocos.
* **Blocos independentes** — extração cirúrgica: `seek(blocks_start + off)`,
  descomprime 1 bloco, valida `sha256_out`. Blocos zstd maiores que 1 MiB
  são gravados como **1..N frames de ≤1 MiB** (v1.4 — ver seção 7).

Schema do índice:

```sql
files(id, path, block_id, ext, size, csize, codec, mtime, text, meta)
files_fts          -- FTS5 (porter unicode61) com content='files'
edges(src, dst, kind)   -- same_day:… | same_gps:… | same_doc:<CPF/CNPJ>
embeddings         -- vec0(embedding float[384], chunk_size=64)  [sqlite-vec]
meta(k, v)
```

## 3. O que é REAL no POC × o que é PLUG-IN de produção

| Componente | POC (Python, aqui) | Produção (Rust + ONNX) |
|---|---|---|
| Roteador de Atenção (imagens) | Energia de bordas em grade 16×16: média dos top-20 px/célula, limiar `max(55, μ+0.6σ)`, dilatação 1 célula | **YOLOv8-nano / PaddleOCR** via crate `ort` — bounding boxes de texto, rosto, tabela, assinatura (~30 ms CPU) |
| Zona de foco × periferia | Foco: sem desfoque · Periferia: GaussianBlur(2.5) → AVIF q70 (ou JPEG q72). **Variante `--target-ssim S`** (v1.17): AVIF uniforme com `q` por imagem buscado até o SSIM alvo — sem adivinhar `q` | Máscara por caixas + qualidade 90–95% no foco / 20–30% na periferia, AV1 per-tile |
| Áudio/Vídeo | `store` (já são comprimidos) | **Silero VAD** (ort): bitrate alto com fala, baixo em silêncio |
| Extração de texto | `.txt/.py/.csv/…` + `pypdf` + **tesseract `por+eng` nas imagens** (OCR no pack, bytes originais) | + OCR do próprio roteador (custo zero — reaproveita o que a Fóvea já rodou) |
| Embeddings | **all-MiniLM-L6-v2** ONNX 384-d (fastembed, ~7 ms) com fallback **hashing blake2b v1**; id em `meta.embed_model` (FORMATO §4.2). Modo `auto` usa **só o cache — nunca baixa** (fix v1.16: sem rede a1ª chamada travava ~40 s); `pack --embed {auto,hash,minilm}` explícito, leitura ausente ⇒ `ERR_EMBED` | **BGE-micro** quantizado ~25 MB (ort/candle) |
| Núcleo | Python 3.13 | **Rust**: `zstd`, `ravif`, `rusqlite` (FTS5+sqlite-vec embutidos), `ort` |
| UI | CLI | **Tauri v2** — linha do tempo, grafo, busca; Android/iOS no mesmo código |

Contrato estável entre as versões: `route(path, bytes, mode) -> Routed(payload,
codec, text, meta)` e `embed(text) -> [f32; 384]` — trocar o placeholder por
modelo real não muda uma linha do container/indexer.

## 4. Resultados medidos (amostra demo: 8 arquivos, 702 KB)

| Modo | Blocos | Arquivo final | Overhead | Observação |
|---|---|---|---|---|
| Fiel (sem perdas) | 701 KB (99,9%) | **872 KB (124%)** | 171 KB | bytes originais intactos; o arquivo final fica MAIOR que a entrada porque o índice fixo (~168 KB) pesa em pacote pequeno |
| **Fóvea** | **125 KB (17,8%)** | **296 KB (42,2%)** | 171 KB | 3,9 s no total (OCR + MiniLM; seria ~1,5 s sem eles) |

> **Auditoria visual (Kimi, v1.12) → correção v1.13.** O roteador fóvea
> tinha a **máscara do desfoque invertida**: as caixas de foco recebiam
> blur e a periferia ficava nítida — "todo o texto desfocado" no relatório.
> Corrigido em `router.py` (foco = original, periferia = desfoque).
> **Todos os números abaixo são pós-correção.** Atenção aos percentuais
> antigos: os "14,5%" citados em auditorias antigas contavam só os blocos
> (índice excluído) — o arquivo completo é o que o disco vê.

Por arquivo no modo fóvea (pós-correção, SSIM = qualidade vs original):

| Arquivo | Original → Bloco | Ganho | Qualidade |
|---|---|---|---|
| `IMG_8492_nota_fiscal.jpg` | 136 KB → 30,9 KB (AVIF) | **4,4×** | SSIM **0,9998** (recorte de texto 0,9997) |
| `IMG_8493_nota_2.jpg` | 130 KB → 31,7 KB (AVIF) | **4,1×** | SSIM **0,9998** |
| `paisagem_itacoatiara.jpg` | 402 KB → 29,2 KB (AVIF) | **13,8×** | SSIM **0,9981** — céu/liso desfocado, vegetação nítida |
| textos/código/csv | → zstd level 3 | ~4–6× | sem perdas |
| `recibo_voz.wav` | store | VAD é plug-in | sem perdas |

No **corpus real do Drive** (15 arquivos, 4,91 MB; benchmark v4): fovea
completo = **51,4%** da entrada, vs tar.zst 85,6%,7z 85,6% e fidel 92,9%;
SSIM médio do fovea **0,9655** (mesma qualidade perceptual da AVIF uniforme
só em q30 — nesse empate a AVIF+tar.zst ainda é 26% menor, o trade-off
documentado abaixo).

Demostrações da Camada #4 rodando no pacote final:

* `peek` → timeline, codecs, arestas — **sem descompactar** (só header+índice).
* `search "nota fiscal serviço"` (FTS5) → acha as notas pelo **texto OCR**
  da foto (v1.14) — snippet mostra CNPJ/tomador lidos pelo tesseract.
* `search --semantic` → kNN sqlite-vec sobre os 384-d (MiniLM, com o
  backend do próprio índice — FORMATO §4.2).
* `graph` → 9 arestas: `same_day` (7), `same_doc:123.456.789-00` (CPF nos 2
  documentos), `same_gps:-3.000,-60.000` (EXIF das 2 fotos).
* `extract` → 1 bloco, sha256 validado, milissegundos.

## 5. Decisões de formato que valem para a versão Rust

1. **Offsets relativos** à região de blocos no header → o tamanho do JSON não
   entra em recursão com os próprios offsets.
2. **`sha256` (original) + `sha256_out` (conteúdo do bloco)** → no modo fóvea o
   bloco é a imagem re-encodificada; a integridade valida o que será extraído.
3. **`chunk_size=64` no vec0** → o default (1024) pré-alocava 1,5 MB de índice
   para 8 vetores; 164 KB → ~128 KB de embeddings só com esse ajuste.
4. **`store` para A/V e `store` para imagens no modo fiel** → nada de re-encodar
   o que já é comprimido sem perda.
5. Índice como **SQLite standalone serializado** (bytes) em vez de `sqlite3
   deserialize` → portável entre builds; em Rust, `rusqlite` + backup API.

**Formato v1.0 final CONGELADO (v1.12):** a especificação completa
está em `FORMATO_V1.md` — layout e **ordem de validação** (cada caso
com UM código: `fsize<12`→`ERR_TRUNC` antes do magic; `hlen` que não
cabe→`ERR_HEADER`; `ilen` que não cabe→`ERR_INDEX`;
`index_len≠ilen`→`ERR_HEADER`), **schema de campos obrigatórios**
(campo ausente/errado ⇒ `ERR_HEADER`, nunca exceção crua), **`path`
único** (`ERR_DUP`), **índice SQLite obrigatório** (`ERR_INDEX` —
qualquer falha na abertura, incl. `UnicodeDecodeError` de schema
corrompido; conteúdo FTS/embeddings/edges declarado FORA do contrato
v1), MAC/KDF (`kdf.algo` exigido; `mac` não-string→`ERR_HEADER`,
inválido→`ERR_MAC`), regras do decoder zstd (frame único com
`fcs≠usize`→`ERR_USIZE`), semântica de extração e a **tabela de
códigos de erro estáveis** (§7 — a mensagem é livre, o código é o
contrato).

Os **bytes de referência** estão em `vetores/`: 5 pacotes válidos
(fidel, fovea, protegido, bordas com arquivo vazio + caminho com
acento, frame `-1` legítimo) + **9 ataques** recusados pelo código
(magic, usize, loop, mac, skippable, lixo, teto, **version**,
**soma**), com `sha256` de cada arquivo e de cada extração em
`vetores/contrato.json` (humano: `vetores/VETORES.md`).
Verificação dupla: `python3 verificar_vetores.py` (50 checagens,
incl. §5 de destinos) e `python3 verificador_independente.py`
(45 — segunda implementação escrita só a partir da spec, sem
importar `seuformato`). **Não regenerar** os pacotes — mudou bytes,
mudou a versão (v2).

## 6. Roadmap → Rust + Tauri v2

1. **`seufmt-core` (crate)** — portar `container`/`router`/`indexer`
   (`zstd`, `ravif`, `rusqlite` bundled, `sqlite-vec` static).
2. **`ort` + modelos** — YOLOv8-nano (bboxes) e Silero VAD; exportar p/ ONNX
   e versionar dentro do binário.
3. **Embeddings reais** — `ort` + all-MiniLM-L6-v2 int8 (~25 MB), mantendo
   `embed(text) -> [f32; 384]` (compatível com os índices já gerados).
4. **Tauri v2** — UI web compartilhada p/ Windows/macOS/Linux/Android/iOS:
   visualização instantânea (timeline + grafo + busca) lendo só o cabeçalho.
5. **Modo paralelo** — rayon para rotear arquivos em lote; a "thread paralela
   que alimenta o Cérebro" do seu doc vira pipeline por bloco.

## 7. Auditoria externa (teste com IA — Claude) e correções aplicadas

**v1.1** — a Ia de teste recebeu o zip e executou a suíte completa. Resultado:
**1 bug bloqueante + 3 funcionais + 5 problemas de segurança**:

| # | Achado | Correção aplicada |
|---|---|---|
| 1 | `sqlite_vec.load` sem `enable_load_extension` → `not authorized` em SQLite ≥ 3.53 | `_load_vec()` habilita → carrega → desabilita (também no `build_index`) |
| 2 | `extract` sem `-o` → `AttributeError` (`str` sem `.parent`) | `Path(Path(b["path"]).name)` |
| 3 | Índice corrompido vazava o `fp` aberto | `open_archive` com try/except que fecha `fp`; `open_index` fecha o db e remove o tmp; erros viram `ArchiveError` |
| 4 | `ZstdError` cru + busca por sufixo confusa | erro embrulhado em `ArchiveError`; busca do membro em 3 níveis: exato → fronteira de diretório → substring (ambiguidade lista os candidatos) |
| S1 | **Bomba de descompressão** (9,6 KB → 300 MB) | `max_output_size = usize` **e** teto de expansão 5000×csize+1MB, + exigência de saída exatamente `usize` *(v1.1 — insuficiente, ver v1.2)* |
| S2 | sha256 não autentica (atacante reescreve o header) | **MAC opcional**: HMAC-SHA256 sobre header canônico + índice, chave via PBKDF2-SHA256 (200k iterações, salt 16 B). `--passphrase` / `SEUFMT_PASSPHRASE`. Sem passphrase: só integridade acidental (explícito). |
| S3 | `pack` seguia symlinks → exfiltração | `os.walk(followlinks=False)` + skip de symlinks |
| S4 | `hlen`/`ilen`/`off`/`csize` sem validação (até 4 GB de alocação) | tudo validado contra `fstat` antes de ler; header teto de 64 MB |
| S5 | `meta.root` vazava caminho absoluto do empacotador | removido do índice |
| — | `created_at` sem timezone | ISO 8601 com offset (`datetime.now().astimezone()`) |

Testes de regressão da auditoria, re-executados após as correções: bomba
bloqueada (usize forjado baixo e inflado), `hlen=0xFFFFFFFF` recusado, 5×
índice corrompido sem vazamento de fd, extract sem `-o`, substring `nota_2`,
MAC detectando 1 byte flipado no índice, symlink ignorado, repack nos 2 modos
com as mesmas medidas do relatório (fidel 684,6 KB de blocos / fovea 99,7 KB =
14,5%).

### Re-execução v1.1 → correções v1.2

A segunda passada confirmou **8 de 10 itens** e reprovou S1 e S2 — ambos
corrigidos nesta versão:

| Item | Achado v1.2 (reproduzido) | Correção v1.2 |
|---|---|---|
| S1 ❌ | No `python-zstandard` 0.25, `max_output_size` só vale quando o frame **não** declara `content size`. A bomba (9.174 B declarando 300 MB no frame) descomprimiu com `usize` honesto: o parâmetro foi ignorado | `router.decompress` lê `zstd.frame_content_size(payload)` **antes** de descompactar e recusa se `≠ usize` ou `> teto` (5000×csize+1MB) — validação antes de qualquer alocação. Frames sem tamanho declarado (`-1`) continuam cobertos pelo `max_output_size`, que nesse caso funciona. Frames concatenados não inflam: `decompress()` lê só o primeiro |
| S2 ⚠️ | **Downgrade**: apagar `mac`/`kdf` do header fazia o pacote abrir como "plain" sem aviso — mesmo com passphrase informada (`peek(passphrase=...)` passava com `protected=False`) | `_verify_mac` **recusa** quando há passphrase e o header não tem MAC ("possível downgrade"). CLI avisa em stderr em todo comando que abre pacote sem MAC, e `peek` mostra `protegido: sim (HMAC-SHA256)` / `NÃO (sem autenticação)` |
| peek/CLI | proteção não aparecia na saída | linha `protegido:` no `peek` + aviso padrão |

Regressão v1.2: réplica da bomba da Claude (300 MB, nível 22) → **recusada em
0,1 ms com RSS estável** (sem pico de 300 MB), nos dois modos de `usize`;
downgrade com passphrase → `exit 1` com mensagem clara; pacote plain → aviso no
stderr; medidas de repack idênticas (fidel 872.260 B / fovea 273.514 B, blocos
102.077 B = 14,5%); FTS5, semântico, grafo, sha256 e path traversal OK.

### Re-execução v1.2 → correções v1.3

S1 e S2 confirmados corrigidos (bomba e downgrade reproduzidos com variações;
RSS estável; fds 4→4 em 40 aberturas falhas). Achado novo e observações:

| # | Achado v1.2 | Correção v1.3 |
|---|---|---|
| 1 — DoS pelo KDF | `kdf.iter` é lido do header **antes** do MAC: `10^10` estourava com `OverflowError` cru; `10^9` travava o leitor ~2 min (3M iterações ≈ 0,4 s) | Intervalo rígido `100_000 ≤ iter ≤ 10_000_000` (pack usa 200k) validado **antes** do `pbkdf2`, com tipos exigidos (`int`, não `bool`/`str`/`float`). Salt também validado: base64 estrito, 8–64 B (um salt gigante rehasharia a cada iteração). Tudo vira `ArchiveError` — header é dado não confiável até o MAC |
| 3 — Multi-frame | 1º frame honesto + bomba era aceito (só o 1º lia; inofensivo, mas lixo não detectado) | `decompressobj` em pedaços: decodifica o 1º frame com **teto por pedaço** (cobre frame que mente o `content size`) e recusa `unused_data` ("N B de dados após o primeiro frame — multi-frame recusado") |
| 4 — Mensagem do streaming | frame legítimo sem tamanho declarado + ratio alto via "did not decompress full frame", sem dizer que o teto era o motivo | erro embrulhado com contexto: "zstd recusou (limite X B / teto Y B — frame sem tamanho declarado pode exceder o teto)" |
| 4b — Skippable | recusa dependia do acaso do decoder | checagem explícita do magic zstd (`28 B5 2F FD`) antes de qualquer coisa |
| 2 — Salt/iter fixados pelo leitor | seria a solução definitiva, mas muda o formato | **não aplicado** — anotado para o formato v2 (junto com Ed25519) |

Regressão v1.3: 8 variantes de KDF inválido (`iter` float/str/bool/10^10/10^8/1,
salt 81 B, salt não-base64, `kdf` lista, `mac` inteiro) → **todas
`ArchiveError` em ≤0,2 ms, nenhuma exceção crua**; `iter=10^9` que travava
~2 min agora cai em 0,1 ms; pacote legítimo com MAC → peek/extract OK;
repack idêntico (fidel 872.258 B / fovea 273.514 B / blocos 102.077 B);
FTS5 (2), semântico (8), grafo (9), sha256 byte a byte OK; demo de 10 etapas
com os testes de KDF embutidos na etapa 10.

Trade-off do teto 5000× confirmado pela auditoria: 50 MB de `A` → 1.619 B é
recusado de forma determinística (teto ≈ 9 MB) — documentado e aceito.

### Re-execução v1.3 → correções v1.4 (bloqueio: consistência pack→extract)

S1/KDF/multi-frame/skippable/lying-frame confirmados (18 variações de header,
frames que mentem o tamanho recusados com RSS estável). **Bloqueio novo:**
o `pack` gerava pacotes que o `extract` recusava — `zeros.bin` (10 MB) e
`rep.log` (8,8 MB) passavam no teto 5000× no pack e eram irrecuperáveis.

**Correção (chunking, opção completa sugerida pela auditoria):**

1. **`_zstd` grava frames de até 1 MiB.** Como o teto é
   `5000×csize + 1 MiB`, o constante +1 MiB cobre **qualquer** frame de
   ≤1 MiB (saída máxima de um frame) — a regra nunca pode recusar o que o
   pack gerou, mesmo com ratio ≫5000× (zeros, logs, imagens esparsas).
2. **`decompress` passa a decodificar 1..N frames**, aplicando por frame as
   mesmas validações (magic, `fcs > usize` no frame 1, `fcs > teto`,
   `soma + fcs > usize`, `fcs == saída`), com `usize` total no fim.
   Frames `-1` (sem tamanho) continuam no caminho `max_output_size`.
3. **Observação de projeto (índice > blocos):** texto indexado por arquivo
   limitado a **32 KiB** (`INDEX_TEXT_MAX`), com flag
   `meta.index_text_truncated`. No repro da auditoria o índice caiu de
   10,1 MB para **0,2 MB** (18,5 MiB → 0,3 MiB no total).

Mensagens que mudam (comportamento de recusa preservado): multi-frame
*honesto* agora é aceito (era "dados após o primeiro frame"); lixo após o
último frame virou "N B de dados após um frame zstd (lixo ou skippable —
recusado)"; bomba como 2º frame cai em "fcs > teto" do frame 2.

Regressão v1.4: **28/28** — todas as mensagens v1.2/v1.3 da suíte da
auditoria (bomba honesta "> teto", forjado "mas usize", streaming com teto,
skippable, multi-frame bomba, 1 B de lixo), 12 variantes de KDF, downgrade,
byte flipado → MAC, repack idêntico (fidel 872.258 B / fovea 273.514 B),
FTS5/semântico/grafo/sha256, arquivo antigo single-frame ainda extraindo, e a
nova **etapa 11 do demo**: `zeros.bin` 10 MiB + `rep.log` 8,8 MB → pack →
extract byte a byte, com índice de 0,2 MiB.

### Re-execução v1.4 → correções v1.5 (regressão grave: loop `-1` + enchimento)

A auditoria confirmou o bloqueio resolvido (ida e volta em 332 MiB, bordas do
chunk de 1 MiB, extração de 120 MB) e achou **1 regressão grave + 1 fragilidade**,
ambas corrigidas:

| # | Achado v1.4 | Correção v1.5 |
|---|---|---|
| 🔴 Loop no ramo `fcs == -1` | `remaining` nunca avançava → o mesmo frame era decodificado até estourar o `usize` forjado: frame de **49 B com `usize=1 GiB` alocava ~1 GB** (10 GiB → 10 GB), sem senha; eframe `-1` legítimo era recusado com "limite 1 B" | O frame avança via `unused_data` + não-fed (`consumido > 0` garante terminação). Teste: **0,4 ms, pico +2 MB** (era ~1 GB). Frame `-1` legítimo com `usize` exato volta a extrair (paridade v1.3) |
| ⚠️ Teto por frame inflável | `cap_now` usava `len(remaining)` — enchimento válido depois da bomba ampliava o teto: bomba de 300 MB + 1 MiB de filler era **aceita** (315 MB) | **Guarda de expansão sobre o input CONSUMIDO do frame**: `saída_frame ≤ consumido × 5000 + 1 MiB`, checada a cada pedaço de `DECODE_STEP=512 B`. O enchimento não é consumido durante o frame da bomba → recusado em **12 ms, pico +0 MB** (era 315 MB aceitos) |
| Extração em memória | `extract` materializava a saída duas vezes (`bytearray` + `bytes`) | **Streaming**: pedaços vão direto para o disco com **sha256 incremental**; `store/avif` copiam em pedaços de 1 MiB; `pack` calcula `sha256_out` via sink. Memória = buffer de pedaço + payload comprimido |
| Sem corte de disco | — | `extract --max-size 100MB` (e parâmetro `max_size=` na API) recusa o bloco **antes** de escrever se `usize` exceder |

Por que funciona (verificado empiricamente): o `python-zstandard` é
**incremental** — a saída sai em pedaços transitórios (RSS plano mesmo com
bomba de 300 MB), então a guarda por pedaço limita o pico a
`DECODE_STEP × 32 KiB ≈ 16 MB` no pior caso (bloco RLE de 128 KiB a cada ~4 B)
e o teto efetivo por frame passa a ser `consumido × 5000 + 1 MiB`, que o
enchimento não consegue inflar.

Mudança de mensagem: frames `-1` agora passam pela mesma guarda ("expansão de
… excede o teto (5000× + 1 MiB)"); o caminho antigo
"zstd recusou (limite … / teto …)" foi removido junto com o loop.

Regressão v1.5: **31/31** — ataques de RAM (usize 1 GiB/10 GiB, enchimento),
mensagens v1.2–v1.4 ("> teto", "mas usize", skippable, lixo 1 B e no fim,
bomba como 2º frame, usize curto/longo, multi-frame honesto 3×1 MiB), 4
variantes de KDF/MAC, repack idêntico, FTS5/semântico/grafo, extração byte a
byte em zstd e store, `zeros.bin`/`rep.log` streaming, `--max-size`, e demo de
**12 etapas** (nova etapa 12 com os quatro testes acima).

**Modelo de ameaça restante (para a porta Rust):** o MAC com passphrase
protege contra adulteração por terceiros que não sabem a senha; sem senha,
qualquer um pode reescrever header+índice+hashes. A autenticidade forte
(sem segredo compartilhado) exige **assinatura Ed25519 do header** — item de
roadmap. Para o formato v2, considerar também **salt/iter fixados pelo leitor**
(observação 2 da auditoria v1.3), eliminando o KDF do header não confiável.

### Re-execução v1.5 → correções v1.6 (destino apagado + O(n²) + disco)

A terceira passada confirmou as duas correções da v1.5 (loop `-1` em 1,4 ms,
enchimento em 12 ms, ambos +0 MB de RSS) e achou **1 regressão bloqueante +
2 problemas de desempenho/ambiente**, todos corrigidos:

| # | Achado v1.5 | Correção v1.6 |
|---|---|---|
| 🔴 Extração falhada apaga o destino | `open(out, "wb")` truncava o arquivo na abertura e, em qualquer falha, `out.unlink()` **removia o arquivo que já existia** no caminho de destino (reproduzido: `precioso.txt` e `precioso2.bin` apagados por sha256/decode falho; na v1.4 o destino sobrevivia) | **`<destino>.part` + `os.replace` atômico**: a extração grava só no temporário no mesmo diretório; em falha remove apenas o `.part`; o destino só é trocado depois do sha256 confirmar. No sucesso continua sobrescrevendo (semântica v1.4 — `--force` descartado por compatibilidade). Verificado: destino intacto em 3 caminhos de falha (membro inexistente, sha256, decode), sem resíduo `.part` |
| ⚠️ Decodificação quadrática | `remaining = unused + remaining[fed:]` copiava o payload inteiro a cada frame: dados incompressíveis em frames de 1 MiB → 60/120/240 MB em **0,9 / 5,4 / 22,6 s**; RSS de **489 MB** no extract de 120 MB | **Janela `bytearray` com índice de posição** (sem recortes — fim do O(n²)) + **leitura dos frames em streaming do próprio arquivo** via `_BlockReader` limitado ao `csize` (chunks de 1 MiB, compactação amortizada ≥ 4 MiB, `memoryview` para o decoder). Medido: **0,32 / 0,63 / 1,22 s** (linear) e **RSS +0 MB** mesmo em 240 MB |
| ⚠️ Disco sem `--max-size` | bloco de 50 KB (1.024 frames `-1` de 49 B) com `usize=1 GiB` forjado → o extract gravou **1 GiB em disco** (1,4 s) antes do sha256 falhar | **`DEFAULT_MAX_SIZE = 8 GiB`** no `extract` (`max_size=None` → teto padrão; `0` → desliga; CLI `--max-size off`). Recusa em **0,13 s** sem tocar o destino. Defesa real continua sendo o MAC: o `usize` vive no header autenticado — sem passphrase o header é forjável e o teto é apenas corte de danos |

Regressão v1.6: **36/36** — as defesas v1.2–v1.5 (loop `-1`, `-1` legítimo,
enchimento, "> teto", "mas usize", frame truncado, magic, versão, bomba como
2º frame, usize curto/longo, multi-frame honesto, 4 variantes de KDF/MAC,
repack fidel idêntico, fovea = `sha256_out`, FTS5/semântico, streaming byte a
byte, `--max-size`/`off`) + as novas de atomicidade (destino preservado,
`.part` limpo) e teto padrão de 8 GiB. Demo com **13 etapas** (nova etapa 13:
destino precioso sobrevive a extração falhada). Desempenho medido à parte:
60/120/240 MB incompressíveis → 0,32/0,63/1,22 s, RSS +0 (era O(n²) com
pico de bloco inteiro em RAM).

### Re-execução v1.6 → correções v1.7 (temporário `.part` previsível)

A quarta passada confirmou as três correções da v1.6 (destino preservado na
falha, extração linear **0,21 / 0,35 / 0,71 s** com RSS **+9 MB**, teto de
disco recusando em 0 ms) e achou **1 problema novo** — o nome previsível do
temporário — corrigido antes da liberação:

| # | Achado v1.6 | Correção v1.7 |
|---|---|---|
| ⚠️ Temporário `.part` de nome previsível | `open("<destino>.part", "wb")`: (1) **seguia symlink** — `ok.txt.part → vitima.txt` trocava o conteúdo de `vitima.txt`; (2) **destruía um `.part` pré-existente** do usuário (truncado e renomeado por cima no `os.replace`) | **`tempfile.mkstemp(dir=destino, prefix="."+nome, suffix=".part")`** com `O_EXCL` e nome aleatório: não segue symlink nem colide com arquivo existente. Em falha remove **só** esse temporário; `os.replace` no sucesso continua igual. Permissões devolvidas ao padrão de `open` (`0666 & ~umask` — o `mkstemp` cria 0600) |

Testes novos (demo etapa 14 + regressão): vítima atrás de symlink intacta;
`.part` pré-existente preservado; extração byte a byte; nenhum temporário
oculto residual após falha. **Regressão v1.7: 40/40**, demo **14 etapas**.

Observações da auditoria (não bloqueantes — viram limitações, abaixo):
pacotes legados com frame único (v1.0–v1.3) guardam o frame inteiro na
janela (120 MB → pico ~247 MB; o pack atual usa frames de 1 MiB → 44 MB);
o teto de 8 GiB é corte de danos (1 GiB ainda é consumível em 1,1 s dentro
do teto — sem MAC o `usize` é forjável, e o MAC é a defesa real); e `pack`
ainda lê o arquivo inteiro em memória. O zip desta entrega é limpo — as
"sobras de teste" (`_adulterado.seu`, `precioso.txt`…) são saídas da demo
rodando no diretório do usuário, não do pacote.

### Re-execução v1.7 → correções v1.8 (permissões e destinos especiais)

A quinta passada confirmou os dois achados do `.part` (symlink e `.part`
pré-existente; 60 extrações falhas seguidas sem vazamento de fd; unmask
077 e 022 corretos) e achou **3 efeitos colaterais do `os.replace`**:

| # | Achado v1.7 | Correção/decisão v1.8 |
|---|---|---|
| ⚠️ Permissão afrouxada ao sobrescrever | destino existente com 0600 virava 0644 — o temporário tem `0666 & ~umask` e o `open("wb")` antigo preservava o modo do arquivo | Antes do `replace`, copia `st_mode` (e `uid`/`gid` quando possível, `chown` best-effort) do destino para o temporário: **0600 segue 0600**; arquivo novo mantém o padrão do `open` |
| ℹ️ Destino que é symlink | `link.txt → alvo.txt` era substituído por arquivo comum (alvo intocado) — mudança em relação ao `open()` que seguia o link | **Comportamento mantido** (não escrever atrás do link é seguro e desejável); documentado no docstring do `extract` |
| ⚠️ Destino que é diretório | `IsADirectoryError` cru citando o nome aleatório do temporário | Checagem **antes de escrever**: `ArchiveError("destino é um diretório: …")`; o `os.replace` também embrulha `OSError` em `ArchiveError` |

Testes novos (demo etapa 15 + regressão): destino 0600 preservado na
sobrescrita; symlink substituído com alvo intacto; diretório recusado com
mensagem clara. **Regressão v1.8: 50/50** (43 + 7 de OCR/embeddings),
demo **15 etapas**. Com isto o
POC está pronto para virar **formato v1 congelado** com vetores de teste
(arquivos `.seu` conhecidos para a porta Rust).

## 8. Limitações conhecidas (não são bugs)

* **Fóvea `focus` = experimental** (decisão da auditoria v1.16:
  em qualidade igual o AVIF uniforme ficou 26% menor e o OCR do
  fóvea perde —93,9% vs 97,4%). **Critério de corte para reavaliar**:
  com ≥20 fotos de documentos e OCR medido sem `autojunk`, o fóvea
  precisa ficar **≥15% menor** que o AVIF uniforme com SSIM por
  imagem **em escala `full` (tamanho cheio ladrilhado — a reduzida
  favorece o fóvea, pois o desfoque some ao reduzir)** empadado e
  OCR igual ou melhor — senão o modo sai do produto. Até lá: valor no produto = busca (OCR + MiniLM) e o
  modo `--target-ssim` uniforme como alternativa medida.
* **MiniLM na primeira vez**: o modo `auto` nunca baixa — se o cache
  (`~/.cache/seuformato/fastembed`) está vazio, o pack grava v1;
  `pack --embed minilm` uma única vez ativa o modelo (download ~3 s
  com rede). Sem rede o `--embed minilm` falha com `ERR_EMBED`.
* **`--target-ssim`**: busca binária do `q` em **duas fases** —
  reduzida (≤1024) acha o `q₀` barato, depois verifica em **escala
  `full`** (SSIM cheio ladrilhado 1024², média ponderada — padrão;
  `--ssim-scale 1024` = qualidade "em tamanho de tela", mais barata,
  esconde perdas de textura fina). `meta.ssim` + **`meta.ssim_scale`**
  dizem o valor e a escala; grade até q1; `scikit-image` obrigatório —
  ausente ⇒ erro claro, nunca `store` silencioso; imagem que falha
  degrada p/ store **com aviso no resumo** (`uniform_errors`); foto
  12 MP ≈ 10 s / ~550 MB (busca reduzida + verificação ladrilhada;
  era 34 s / 1,7 GB em tamanho cheio sem ladrilhar).
* **`same_day` vira estrela** quando todos os mtimes são iguais (amostra);
  o centro é arbitrário (primeiro do grupo ordenado por caminho).
* **Busca semântica sempre devolve `k`** — não há limiar de corte ainda.
* **Pacotes legados com frame único**: extração de bloco grande de um
  pacote v1.0–v1.3 (antes dos frames de 1 MiB) guarda o frame inteiro na
  janela — pico de RAM proporcional ao frame (~247 MB p/ 120 MB); o pack
  atual não gera esse formato.
* **`pack` lê o arquivo inteiro em memória** — pendente para a porta Rust
  (streaming no `pack`).

## Estrutura

```
FORMATO_V1.md   # especificação CONGELADA do formato v1 (contrato da porta Rust)
vetores/        # bytes de referência + contrato.json (NÃO regenerar)
verificar_vetores.py  # 1ª implementação: vetores + §5 (50 checagens)
verificador_independente.py  # 2ª implementação (só da spec; 45)
benchmark.py    # .seu vs tar.zst/7z/AVIF em corpus real (análise)
seuformato/
  router.py     # Camada #3 — Roteador de Atenção + Fóvea (AVIF/JPEG, zstd)
  embed.py      # Camada #4 — embeddings locais (placeholder p/ MiniLM)
  indexer.py    # Camada #4 — SQLite + FTS5 + edges + sqlite-vec
  container.py  # Contêiner — pack/peek/search/extract/graph/timeline + MAC
  cli.py        # interface de linha de comando (--passphrase)
  demo.py       # gera amostra e roda a demonstração (15 etapas, incl. auditoria)
```
