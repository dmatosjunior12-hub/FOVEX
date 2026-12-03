# Especificação — formato `.seuformato` **v1.0 final (CONGELADO)**

**Status: CONGELADO como v1.0 final.** Este documento + `vetores/` são
o contrato de compatibilidade para qualquer leitor (POC Python =
leitor de referência; porta Rust = alvo). Mudança incompatível =
**formato v2**, nunca uma reescrita deste. Leitor de referência:
`seuformato/container.py` (v1.10). Vetores: `vetores/VETORES.md` /
`vetores/contrato.json` (verificação: `python3 verificar_vetores.py`,
46 checagens).

Esta versão fecha as lacunas apontadas pela auditoria independente:
**índice obrigatório**, **schema de campos**, **unicidade de `path`,
**`sha256` do payload** e **códigos de erro estáveis** (§7).

## 1. Layout físico e ordem de validação

```
offset  campo
──────  ─────────────────────────────────────────────
0       magic            8 B  = "SEUFMT\x01\x00" (ASCII + versão u16 LE)
8       hlen             u32 LE — tamanho do header JSON
12      header           hlen B — JSON UTF-8 (objeto)
12+hlen ilen             u32 LE — tamanho do índice
…       índice           ilen B — banco SQLite (ver §4)
…       região de blocos (fsize − blocos_start) — payloads concatenados
```

`blocos_start = 12 + hlen + 4 + ilen`. O campo `off` de cada bloco é
**relativo a `blocos_start`** (independente do tamanho do header).

Limites do leitor: `hlen ≤ min(64 MiB, fsize − 12)`; `ilen ≤ fsize −
posição − 4`; `fsize ≥ 12`.

**Ordem obrigatória das validações** — cada caso tem UM código;
leitores devem seguir esta ordem para agir igual em mutações:

1. `fsize < 12` ⇒ **ERR_TRUNC** (tamanho ANTES do magic — um arquivo
   de 4 bytes é "truncado", não "mágica inválida");
2. magic ≠ `SEUFMT\x01\x00` ⇒ **ERR_MAGIC**;
3. `hlen > min(64 MiB, fsize − 12)` ⇒ **ERR_HEADER** (é o campo
   `hlen` que está forjado/errado — não se distingue de truncamento,
   e o campo é do header: dado não confiável ⇒ ERR_HEADER, não
   ERR_TRUNC); JSON inválido/não-objeto ⇒ ERR_HEADER (com `hlen`
   válido o JSON está inteiro no arquivo — não existe um caso
   distinto de "JSON cortado": ele cai sempre aqui);
4. `pos + 4 > fsize` (nem os 4 bytes do `ilen` existem) ⇒ ERR_TRUNC;
   `ilen > fsize − pos − 4` (o índice prometido não cabe) ⇒
   **ERR_INDEX**; leitura incompleta ⇒ ERR_TRUNC;
   **`header.index_len ≠ ilen` ⇒ ERR_HEADER** (o campo existe
   justamente para casar com o layout);
5. **schema do header** (§2: ERR_HEADER/ERR_DUP/ERR_VERSION);
6. **MAC**, se presente (ERR_DOWNGRADE/ERR_NEED_PASSPHRASE/
   ERR_KDF/ERR_MAC);
7. faixa dos blocos (ERR_BLOCK/ERR_TRUNC);
8. **abertura do SQLite** (ERR_INDEX) — QUALQUER falha aqui,
   incluindo `UnicodeDecodeError` do SQLite lendo `sqlite_master`
   corrompido, é ERR_INDEX (exceção crua não é contrato);
9. extração (§5).

O header é **dado não confiável** até o passo 6; a validação
estrutural (5) acontece ANTES do MAC — recusar cedo não enfraquece
nada (o MAC cobre os mesmos bytes).

## 2. Header (JSON) — campos obrigatórios

Todos os campos abaixo são **obrigatórios** e devem ter os tipos
exatos; ausente/tipo errado ⇒ **ERR_HEADER** (nunca exceção crua —
`KeyError`/`AttributeError` não fazem parte do contrato):

| campo | tipo | observação |
|---|---|---|
| `version` | int == 1 | outro valor ⇒ ERR_VERSION |
| `mode` | `"fidel"` \| `"fovea"` | |
| `created_at` | string | ISO 8601 com offset |
| `file_count` | int ≥ 0 | deve ser igual a `len(blocks)` |
| `index_len` | int ≥ 0 | deve ser igual ao `ilen` do layout |
| `total_usize`, `total_csize` | int ≥ 0 | informativos |
| `blocks` | lista | ver abaixo |

Campos extras são aceitos (o pack de v1 emite só os acima; o MAC
cobre o JSON inteiro). Um deles já é emitido desde a v1.17:

* `fovea` (opcional) = `{"policy": "uniform", "target_ssim": number}`
  — variante do modo fovea: AVIF com `q` por imagem buscado até o
  SSIM alvo (sem blur/máscara). Ausente = política `focus` do
  roteador de atenção. Leitores devem ignorar campos extras que não
  conhecem (o `mode` continua `"fovea"` — enum intacto; em v2 o nome
  deve virar `image_policy` — nota da auditoria v1.17). O valor
  obtido fica em `meta.ssim` do bloco **junto com `meta.ssim_scale`**:
  `"full"` = SSIM em tamanho cheio ladrilhado (1024², média
  ponderada — alvo honesto no que se vê; padrão desde a v1.19);
  `"1024"` = luminância reduzida (qualidade em tamanho de tela, mais
  barata — esconde perdas de textura fina). Erros de croma do AVIF
  ficam fora das duas escalas. O header grava a escala escolhida em
  `fovea.ssim_scale`.

Cada entrada de `blocks` — **todos os campos obrigatórios**
(ERR_HEADER se ausente/errado):

| campo | tipo | semântica |
|---|---|---|
| `id` | int ≥ 1 | id sequencial |
| `path` | string | ver regras abaixo |
| `ext` | string | sufixo minúsculo com ponto (ex.: `.jpg`) |
| `off` | int ≥ 0 | offset na região de blocos |
| `csize` | int ≥ 0 | tamanho do payload do bloco |
| `usize` | int ≥ 0 | tamanho do conteúdo FINAL |
| `codec` | string | `zstd` \| `store` \| `avif` \| `jpeg` (senão ERR_HEADER) |
| `mtime` | number | epoch segundos (armazenado; não é confiável) |
| `sha256` | hex64 minúsculo | ver §3 |
| `sha256_out` | hex64 minúsculo | hash do conteúdo final |
| `meta` | object | metadados do roteador |
| `proc_ms` | number | tempo de roteamento (informativo) |

**Regras de `path`:**

* não vazio, sem `\0`, não começa com `/`, sem segmento `..`
  (violado ⇒ ERR_HEADER);
* **é ÚNICO no header** — dois blocos com o mesmo `path` ⇒
  **ERR_DUP** (a referência não escolhe o "primeiro"; recusa).

### 2.1 Autenticação (campos extras)

Se protegido, o header inclui:

* `kdf`: `{"algo": "pbkdf2-sha256", "iter": int, "salt": base64}`
  — **`algo` é exigido e deve ser exatamente `"pbkdf2-sha256"`**
  (outro valor ⇒ ERR_KDF — aceitar silenciosamente seria mentira no
  header, o MAC usa pbkdf2); o pack usa `iter=200000`, `salt` de
  16 B; o **leitor aceita** `iter ∈ [100000, 10000000]` e `salt`
  decodificando em 8–64 B (validação ANTES do pbkdf2 — ERR_KDF);
* `mac`: base64 do HMAC-SHA256 com a chave derivada. **Tipos**:
  `mac` não-string ⇒ **ERR_HEADER** (campo malformado); `mac`
  string mas base64 inválido ou não-ASCII ⇒ **ERR_MAC** (a
  comparação não confere — leitores devem tratar `TypeError` do
  `compare_digest` como falha, nunca como exceção crua):

```
chave    = PBKDF2-HMAC-SHA256(passphrase UTF-8, salt, iter)
mac      = HMAC-SHA256(chave, canon(header_sem_mac) || 0x7C || índice)
canon(h) = JSON UTF-8, chaves ordenadas, separadores (",", ":"),
           ensure_ascii=false, SEM o campo "mac"
```

Regras do leitor (v1.2+):

* header **sem** `mac` + passphrase informada ⇒ **ERR_DOWNGRADE**;
* header **com** `mac` + sem passphrase ⇒ ERR_NEED_PASSPHRASE;
* `mac` presente ⇒ `kdf` presente e válido (ERR_KDF); comparação em
  tempo constante; falha ⇒ **ERR_MAC**.

## 3. Região de blocos e integridade

`csize` bytes em `off`, payload bruto por codec:

* **`store` / `jpeg`**: bytes idênticos ao arquivo original
  (`csize == usize`).
* **`avif` / `zstd`**: `usize` = tamanho final; conteúdo final ≠
  payload (`sha256_out` ≠ `sha256`).
* **`zstd`**: payload = **1..N frames zstd** encadeados (o pack gera
  frames de **1 MiB** de input; pacotes legados v1.0–v1.3 podem ter
  um frame único gigante — o leitor aceita, mas gasta RAM ∝ frame).

**Integridade — os dois hashes (decisão da auditoria):**

* `sha256_out` (hash do conteúdo final): **obrigatório e SEMPRE
  conferido** na extração — falha ⇒ ERR_SHA256;
* `sha256` (hash do payload comprimido): **metadado informativo** —
  o leitor NÃO o confere na extração (conferir exigiria reler o
  payload inteiro em janela sem necessidade). Em pacotes protegidos
  o payload está coberto pelo MAC; em pacotes plain não há
  garantia de origem de qualquer forma. É obrigatório no schema
  (§2) para auditoria e ferramentas.

Validação estrutural de todos os blocos (pós-MAC): `off + csize ≤
região`; `store|avif|jpeg: csize ≤ usize`; `zstd: csize ≤ usize +
65536` (ERR_BLOCK).

### 3.1 Regras do decoder zstd

1. magic `\x28\xB5\x2F\xFD` no início do payload — sem ele no
   frame 0 ⇒ **ERR_FRAME_MAGIC** (skippable `\x50\x2A\x4D\x18` no
   frame 0 é recusado com o mesmo código);
2. após um frame válido, qualquer byte que não seja magic zstd:
   skippable ⇒ **ERR_FRAME_SKIPPABLE**, outro lixo (incluindo < 4
   bytes) ⇒ **ERR_FRAME_TRAILING**;
3. pre-checks antes de decodificar cada frame:
   `fcs > usize` (só frame 0) **ou payload de frame único com
   `fcs ≠ usize`** ⇒ ERR_USIZE (regra legada v1.2/v1.3: com um
   único frame no payload, o `fcs` dele deve ser exatamente o
   `usize` — `fcs < usize` também cai aqui, não em ERR_TOTAL);
   `fcs > left×5000+1MiB` ⇒ **ERR_TETO**; `soma + fcs > usize`
   ⇒ **ERR_SOMA**;
4. decode incremental com guarda sobre o **input consumido** do
   frame: `saída_frame ≤ consumido×5000 + 1 MiB` ⇒ ERR_BOMBA;
   frames sem content size (`fcs = -1`) são **aceitos** com a mesma
   guarda (paridade; o pack não gera); `consumo > 0` obrigatório;
5. frame truncado (fonte esgota sem `eof`) ⇒ **ERR_FRAME_TRUNC**;
   `fcs ≥ 0 ⇒ saída == fcs` (ERR_FRAME_FCS); no fim,
   `total == usize` exato ⇒ senão **ERR_TOTAL**.

Nota sobre ERR_BOMBA: a guarda ×5000 fica acima do ratio máximo do
zstd real (~1000×), então ela **não é atingível por frames zstd
bem-formados** — é defesa em profundidade contra payloads
fabricados. Não existe vetor `.seu` para ERR_BOMBA (não é
construível); ERR_FRAME_FCS também não tem vetor (exigiria editar o
campo `fcs` dentro de um frame válido) e é coberto pela regressão do
leitor de referência. ERR_SOMA e ERR_VERSION ganharam vetor no
v1.0 final (`v1_ataque_soma.seu`, `v1_ataque_version.seu`).

## 4. Índice (SQLite) — OBRIGATÓRIO

Blob `ilen` bytes = banco SQLite que o leitor DEVE **abrir antes de
aceitar o pacote** (decisão da auditoria: extração NÃO é independente
do índice — dois leitores agem igual em índice corrompido):

1. os bytes devem formar um SQLite abrível (a referência força a
   leitura com `SELECT count(*) FROM sqlite_master`);
2. o `sqlite_master` deve conter as tabelas `files`, `files_fts`,
   `edges`, `meta`, `embeddings` — senão ERR_INDEX;
3. qualquer `sqlite3.Error` na abertura ⇒ **ERR_INDEX**.

Schema (em `indexer.SCHEMA`):

* `files(id, path, block_id, ext, size, csize, codec, mtime, text, meta)`
* `files_fts` — FTS5 (`path`, `text`) — busca lexical
* `embeddings` — `vec0(embedding float[384], chunk_size=64)`
* `edges(kind, src, dst, …)` — grafo de conexões
* `meta(k, v)`

O índice é **dado não confiável** sem MAC; com MAC, está coberto.
`INDEX_TEXT_MAX = 32 KiB` por arquivo (corte +
`meta.index_text_truncated`).

### 4.1 FORA do contrato v1

* **Conteúdo** do índice — valores FTS, embeddings e edges — não
  faz parte do contrato de compatibilidade v1; só a **estrutura**
  (tabelas acima, banco abrível) e o vínculo com o MAC.
* O **algoritmo do embedding** (`embed(text) → [f32; 384]`, hashing
  trick do POC) **não é especificado aqui** e portas não precisam
  reproduzi-lo para passar no contrato. Ele será substituído por
  MiniLM no roadmap (item 3) — aí nasce o contrato de embeddings
  (v2 ou extensão v1.x documentada).
* Frames legados > 1 MiB, streaming no pack, Ed25519, salt/iter
  fixados: itens de v2 (§7 antigo).

### 4.2 Contrato de embeddings (extensão documentada — v1.14)

O backend que produziu a tabela `embeddings` é identificado pela chave
`meta.embed_model` — o §4.1 previu este momento:

* `blake2b-unigram-v1` — hashing trick do POC; **chave AUSENTE =
  este** (índices gerados antes da v1.14);
* `minilm-l6-v2` — all-MiniLM-L6-v2 (ONNX via fastembed, 384-d,
  L2-normalizado). Padrão de packs novos quando o modelo está
  disponível; sem ele o pack cai no v1 e grava `blake2b-unigram-v1`
  (fallback honesto — o índice nunca mistura backends).

Regras de uso:

1. consulta semântica DEVE embutir a consulta com o backend do
   `meta.embed_model` do índice lido (ausência = v1);
2. backend do índice pedido e indisponível na leitura ⇒ **`ERR_EMBED`**
   (nunca resultado em backend errado; a leitura NUNCA baixa modelo —
   download é ato explícito do pack, `--embed minilm`);
3. conteúdo dos vetores continua fora do contrato (§4.1) — esta
   seção fixa apenas identificação e regra de uso;
4. índices existentes **não são regerados** (vetores congelados =
   artefato de leitura; mudou = conteúdo de v2).

OCR: o texto de imagens (tesseract `por+eng`, plug-in da Camada #4,
sobre os bytes originais) entra em `files.text`/`files_fts` como
qualquer outro texto — sem chave nova. Tesseract ausente ⇒ texto
vazio: a busca degrada para caminho/metadados, nunca falha.

## 5. Semântica de extração (leitor de referência)

1. Busca do membro em 3 níveis: exato → fronteira de diretório →
   substring; nenhum ⇒ **ERR_NOT_FOUND**; >1 ⇒ **ERR_AMBIGUOUS**.
2. Teto de `usize`: **padrão 8 GiB**; `max_size=0` desliga; violado
   ⇒ **ERR_SIZE** (antes de escrever).
3. Destino que é diretório ⇒ **ERR_DEST** antes de qualquer escrita.
4. Gravação em temporário `mkstemp(dir=destino, prefix="."+nome,
   suffix=".part")` — **nome aleatório + O_EXCL**: não segue
   symlink, não colide com arquivo do usuário; em falha remove **só**
   o temporário (destino intacto); `os.replace` atômico no sucesso.
5. Permissões: destino **existente** → `st_mode`/`uid`/`gid`
   preservados (não afrouxa 0600→0644); destino novo →
   `0666 & ~umask`.
6. `sha256_out` conferido incrementalmente (ERR_SHA256).
7. Frames zstd lidos em janela do arquivo (RAM ≈ janela, não o
   bloco); falha de escrita ⇒ ERR_WRITE.

## 6. Vetores de teste

`vetores/` — bytes congelados (**não regenerar** os pacotes; o
`gerar_vetores.py` é idempotente e só reconstrói
`contrato.json`/`VETORES.md`). Cobertos:

* **válidos** (extração byte a byte): `v1_fidel` (zstd single-frame,
  zstd multi-frame > 1 MiB, store), `v1_fovea` (avif com
  `sha256_out` ≠ `sha256`), `v1_protegido` (KDF/MAC, passphrase
  `seuformato-v1`), `v1_regra_bordas` (**arquivo vazio** + **caminho
  com acento e espaço**), `v1_regra_fcs_menos1` (**frame `-1`
  legítimo que deve ser aceito**);
* **ataques** (recusa pelo CÓDIGO da §7): `magic` (ERR_MAGIC),
  `usize` (ERR_USIZE), `loop` (ERR_TOTAL — fortalecido: schema
  completo, prova que o decoder para em 100 B em vez de expandir
  até 1 GiB), `mac` (ERR_MAC), `skippable`
  (ERR_FRAME_SKIPPABLE), `lixo` (ERR_FRAME_TRAILING), `teto`
  (ERR_TETO), `version` (ERR_VERSION — `version: 2` no header),
  `soma` (ERR_SOMA — dois frames quase incompressíveis com
  `usize` entre o primeiro frame e a soma);
* **§5 comportamental** (no verificador): diretório como destino
  (ERR_DEST), 0600 preservado, symlink substituído com alvo
  intacto, falha preserva destino (ERR_NOT_FOUND), sem `.part`
  residual.

Verificação: `python3 verificar_vetores.py` — 50 checagens (inclui a
§5 comportamental); `python3 verificador_independente.py` — 45
(checagens de disco não aplicáveis ao leitor sem I/O). A segunda
implementação do contrato (escrita só a partir deste documento) deve
passar no MESMO `contrato.json`.

## 7. Códigos de erro (contrato estável)

Toda recusa de arquivo **deve** carregar um destes códigos
(`ArchiveError(msg, codigo=…)` / `CodecError(msg, codigo=…)`). A
**mensagem é livre** (pt-BR na referência); implementações alternativas
devem conferir o **código**. Vetor = tem `.seu` em `vetores/`.

| Código | Condição | Vetor |
|---|---|---|
| `ERR_MAGIC` | magic ≠ `SEUFMT\x01\x00` | `v1_ataque_magic.seu` |
| `ERR_TRUNC` | `fsize < 12`; JSON/`ilen` cortados no arquivo | — (regressão) |
| `ERR_HEADER` | JSON/schema de campo inválido; `hlen` excede o arquivo; `index_len ≠ ilen`; `mac` não-string | — (regressão) |
| `ERR_VERSION` | `version ≠ 1` | `v1_ataque_version.seu` |
| `ERR_DUP` | `path` repetido no header | — |
| `ERR_BLOCK` | faixa/coerência `off/csize/usize` | — (regressão) |
| `ERR_INDEX` | índice suspeito/truncado ou não é SQLite do formato (QUALQUER exceção na abertura, incl. `UnicodeDecodeError`) | — (regressão) |
| `ERR_DOWNGRADE` | passphrase sem `mac` no header | — (regressão) |
| `ERR_NEED_PASSPHRASE` | `mac` presente, sem passphrase | — (regressão) |
| `ERR_KDF` | `kdf`/`iter`/`salt` inválidos | — (regressão) |
| `ERR_MAC` | HMAC não confere | `v1_ataque_mac.seu` |
| `ERR_USIZE` | `fcs > usize` (frame 0) ou frame único com `fcs ≠ usize` | `v1_ataque_usize.seu` |
| `ERR_TETO` | `fcs > left×5000+1MiB` | `v1_ataque_teto.seu` |
| `ERR_SOMA` | `soma+fcs > usize` | `v1_ataque_soma.seu` |
| `ERR_BOMBA` | saída > consumido×5000+1MiB | — (inatingível c/ zstd real) |
| `ERR_EMBED` | `meta.embed_model` pede backend indisponível na leitura (ex.: `minilm-l6-v2` sem cache — leitura nunca baixa) | — (regressão; depende do estado do cache) |
| `ERR_FRAME_MAGIC` | frame 0 sem magic zstd | — (via ERR_MAGIC) |
| `ERR_FRAME_SKIPPABLE` | skippable após frame válido | `v1_ataque_skippable.seu` |
| `ERR_FRAME_TRAILING` | lixo após último frame | `v1_ataque_lixo.seu` |
| `ERR_FRAME_TRUNC` | fonte esgota no meio do frame | — (regressão) |
| `ERR_FRAME` | decode corrompido / consumo 0 | — (regressão) |
| `ERR_FRAME_FCS` | `fcs ≠ saída` | — (regressão) |
| `ERR_TOTAL` | `total ≠ usize` | `v1_ataque_loop.seu` |
| `ERR_NOT_FOUND` | membro inexistente | — (verificador §5) |
| `ERR_AMBIGUOUS` | substring ambígua | — (regressão) |
| `ERR_SIZE` | `usize > max-size` | — (regressão) |
| `ERR_DEST` | destino é diretório | — (verificador §5) |
| `ERR_SHA256` | `sha256_out` não confere | — (regressão) |
| `ERR_CODEC` | falha genérica de codec | — |
| `ERR_WRITE` | falha de gravação | — |
