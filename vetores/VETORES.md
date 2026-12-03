# Vetores de teste — formato .seuformato v1.0 final (congelado)

Bytes congelados; **não regenerar** os pacotes. Qualquer leitor (incl. a porta Rust) deve: abrir os `validos` e reproduzir os `sha256` das extrações; recusar os `ataques` com o **código** documentado (§7 da `FORMATO_V1.md`; mensagens são livres). Fonte da verdade por máquina: `contrato.json` — verifique com `verificar_vetores.py`.

## v1_fidel.seu (modo fidel)
* sha256 do arquivo: `14c21aea8b42161aa3d888b89073dc0a431100f53fa0e172d60b3e5ce0e28b17`
* membros (path — codec — csize/usize — sha256 — sha256_out se diferente):
  * `dados.csv` — zstd — 63/54 — `efade9d5ce1d5653358ce6d5f851a65a400728b98ce3e4e66d3e898ba4f170d2`
  * `foto.jpg` — store — 5554/5554 — `aa0a6c65eae42e23485fd0dee70073934afb745888f1727e7b843b4593d5014b`
  * `grande.txt` — zstd — 286/1189000 — `5539dc0b202a70ef4970ad9737255d1bbedf2e38d0fc3ba711600f5c1e54394d`
  * `texto.txt` — zstd — 159/163 — `52eb2cec6e1d75e50183a643d0de12c07ef6deec7a72774b93d2283a18fad1d3`

## v1_fovea.seu (modo fovea)
* sha256 do arquivo: `6e31a1e0348aafab3c01799027c51cae025bdf5bb0efb81dc89fc7798f4e542d`
* membros (path — codec — csize/usize — sha256 — sha256_out se diferente):
  * `dados.csv` — zstd — 63/54 — `efade9d5ce1d5653358ce6d5f851a65a400728b98ce3e4e66d3e898ba4f170d2`
  * `foto.jpg` — avif — 1311/5554 — `aa0a6c65eae42e23485fd0dee70073934afb745888f1727e7b843b4593d5014b` — saída `58c27361917a5bb1190d52d84e03583a6b9cf852ca4265433c9adceb6c4d44ce`
  * `grande.txt` — zstd — 286/1189000 — `5539dc0b202a70ef4970ad9737255d1bbedf2e38d0fc3ba711600f5c1e54394d`
  * `texto.txt` — zstd — 159/163 — `52eb2cec6e1d75e50183a643d0de12c07ef6deec7a72774b93d2283a18fad1d3`

## v1_protegido.seu (modo fidel) — passphrase `seuformato-v1`
* sha256 do arquivo: `c448d34c1756ac333a098a2e96e1fdd938cb3b0a40f48fa14b20fa6c9dadac6d`
* membros (path — codec — csize/usize — sha256 — sha256_out se diferente):
  * `dados.csv` — zstd — 63/54 — `efade9d5ce1d5653358ce6d5f851a65a400728b98ce3e4e66d3e898ba4f170d2`
  * `foto.jpg` — store — 5554/5554 — `aa0a6c65eae42e23485fd0dee70073934afb745888f1727e7b843b4593d5014b`
  * `grande.txt` — zstd — 286/1189000 — `5539dc0b202a70ef4970ad9737255d1bbedf2e38d0fc3ba711600f5c1e54394d`
  * `texto.txt` — zstd — 159/163 — `52eb2cec6e1d75e50183a643d0de12c07ef6deec7a72774b93d2283a18fad1d3`

## v1_regra_bordas.seu (modo fidel)
* sha256 do arquivo: `c26e0ef45c53787f45046f1ada5e47abb23f39cb966b37eb9f12a3b9d551f93b`
* membros (path — codec — csize/usize — sha256 — sha256_out se diferente):
  * `dados.csv` — zstd — 63/54 — `efade9d5ce1d5653358ce6d5f851a65a400728b98ce3e4e66d3e898ba4f170d2`
  * `foto.jpg` — store — 5554/5554 — `aa0a6c65eae42e23485fd0dee70073934afb745888f1727e7b843b4593d5014b`
  * `grande.txt` — zstd — 286/1189000 — `5539dc0b202a70ef4970ad9737255d1bbedf2e38d0fc3ba711600f5c1e54394d`
  * `subpasta/nota da ção.txt` — zstd — 49/40 — `4b4928f49d06d784a2c68b0c2721a0554ca4cc1f34135a11fe8809cdf39e2643`
  * `texto.txt` — zstd — 169/171 — `681952e906ca0e538b7f5183e0c116a739b7067c511cb951b50a725e7e215d74`
  * `vazio.txt` — zstd — 9/0 — `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`

## v1_regra_fcs_menos1.seu (modo fidel)
* sha256 do arquivo: `1aebba39cacbf64416171c2571a4050cf14e1c3346663b305610666fd9d0d6d5`
* membros (path — codec — csize/usize — sha256 — sha256_out se diferente):
  * `dados.csv` — zstd — 63/54 — `efade9d5ce1d5653358ce6d5f851a65a400728b98ce3e4e66d3e898ba4f170d2`
  * `foto.jpg` — store — 5554/5554 — `aa0a6c65eae42e23485fd0dee70073934afb745888f1727e7b843b4593d5014b`
  * `grande.txt` — zstd — 286/1189000 — `5539dc0b202a70ef4970ad9737255d1bbedf2e38d0fc3ba711600f5c1e54394d`
  * `texto.txt` — zstd — 159/163 — `ddd351f2b6dd2fc3df3d57a6444fa4a9d1d4155c2b659fe6600d614e3b91e79e` — saída `52eb2cec6e1d75e50183a643d0de12c07ef6deec7a72774b93d2283a18fad1d3`

## Ataques (devem ser recusados com o CÓDIGO)

| Arquivo | Operação | Código esperado |
|---|---|---|
| v1_ataque_magic.seu | extract texto.txt (sem passphrase) | `ERR_MAGIC` |
| v1_ataque_usize.seu | extract texto.txt (sem passphrase) | `ERR_USIZE` |
| v1_ataque_loop.seu | extract loop.txt (sem passphrase) | `ERR_TOTAL` |
| v1_ataque_mac.seu | extract texto.txt (passphrase=seuformato-v1) | `ERR_MAC` |
| v1_ataque_skippable.seu | extract dados.csv (sem passphrase) | `ERR_FRAME_SKIPPABLE` |
| v1_ataque_lixo.seu | extract dados.csv (sem passphrase) | `ERR_FRAME_TRAILING` |
| v1_ataque_teto.seu | extract dados.csv (sem passphrase) | `ERR_TETO` |
| v1_ataque_version.seu | extract texto.txt (sem passphrase) | `ERR_VERSION` |
| v1_ataque_soma.seu | extract dados.csv (sem passphrase) | `ERR_SOMA` |

Códigos sem vetor `.seu` (defesa em profundidade; cobertos pela regressão do leitor de referência): `ERR_BOMBA` (guarda de enchimento — inatingível com frames zstd bem-formados: o ratio máximo ~1000× fica abaixo do 5000× da guarda), `ERR_SOMA`, `ERR_FRAME_FCS`, `ERR_VERSION`.
