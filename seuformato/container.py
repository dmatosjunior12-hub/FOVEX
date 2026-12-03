"""Contêiner Inteligente .seuformato — layout físico em blocos.

  [0:8]        magic  "SEUFMT\\x01\\x00"
  [8:12]       u32 LE  tamanho do header JSON
  [...]        header JSON  (modo, blocos com offset RELATIVO, tamanhos, sha)
  [...]        u32 LE  tamanho do índice SQLite
  [...]        índice SQLite  (files + FTS5 + edges + embeddings vec0)
  [...]        região de blocos: cada arquivo = 1 bloco independente
               (zstd | store | avif | jpeg)

Leitura de metadados/busca toca apenas magic+header+índice — nunca os
blocos. Extração cirúrgica: seek direto no offset do bloco pedido.

Segurança (pós-auditoria):
  * hlen/ilen/off/csize validados contra fstat (sem 4 GB de alocação);
  * zstd limitado por `usize` e por fator de expansão (bomba);
  * symlinks nunca entram no pack;
  * opcionalmente o header+índice são autenticados com HMAC-SHA256
    (PBKDF2 a partir de passphrase) — sem passphrase não há garantia
    de autenticidade, só de integridade acidental (ver README).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import stat
import struct
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import indexer, router

MAGIC = b"SEUFMT\x01\x00"
MAX_HEADER = 64 << 20          # teto para o header JSON (hlen forjado)
PBKDF2_ITER = 200_000


class ArchiveError(Exception):
    """Erro do contrato v1. `codigo` é ESTÁVEL (§7 da FORMATO_V1.md) —
    é o que implementações alternativas devem conferir; a mensagem é
    livre (pt-BR no leitor de referência). `codigo=None` em erros
    internos que não fazem parte do contrato."""

    def __init__(self, msg: str, codigo: str | None = None):
        super().__init__(msg)
        self.codigo = codigo


# ------------------------------------------------------- autenticação
def _canon(header: dict) -> bytes:
    """JSON canônico do header SEM o campo mac (ordem fixa de chaves)."""
    h = {k: v for k, v in header.items() if k != "mac"}
    return json.dumps(h, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _mac_b64(key: bytes, header: dict, index_bytes: bytes) -> str:
    digest = hmac.new(key, _canon(header) + b"|" + index_bytes,
                      hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


# Limites do KDF — o header é dado NÃO confiável até o MAC ser verificado,
# então tipos e intervalos são rígidos (v1.3: DoS pelo kdf.iter).
KDF_ITER_MIN, KDF_ITER_MAX = 100_000, 10_000_000   # pack usa 200_000
SALT_LEN_MIN, SALT_LEN_MAX = 8, 64                 # pack usa 16


def _verify_mac(header: dict, index_bytes: bytes, passphrase: str | None) -> None:
    if "mac" not in header:
        if passphrase:
            # v1.2: anti-downgrade — quem informou passphrase EXIGE MAC.
            # Sem isso, um atacante apagaria os campos `mac`/`kdf` e o
            # pacote abriria como "plain" sem qualquer aviso.
            raise ArchiveError(
                "MAC ausente no header apesar da passphrase informada — "
                "recusando (possível downgrade)", codigo="ERR_DOWNGRADE")
        return  # pacote sem autenticidade (modo plain); CLI avisa
    if not passphrase:
        raise ArchiveError("pacote protegido por passphrase "
                           "(use --passphrase ou SEUFMT_PASSPHRASE)",
                           codigo="ERR_NEED_PASSPHRASE")
    if not isinstance(header.get("mac"), str):
        raise ArchiveError("mac inválido no header", codigo="ERR_HEADER")

    kdf = header.get("kdf")
    if not isinstance(kdf, dict):
        raise ArchiveError("kdf ausente ou inválido no header",
                           codigo="ERR_KDF")
    if kdf.get("algo") != "pbkdf2-sha256":
        # o campo é exigido pela spec §2.1; aceitar silenciosamente um
        # algo diferente seria mentira no header (o MAC usa pbkdf2)
        raise ArchiveError(
            f"kdf.algo não suportado: {kdf.get('algo')!r} "
            "(esperado 'pbkdf2-sha256')", codigo="ERR_KDF")

    # 1) iter: inteiro DENTRO do intervalo ANTES de chamar o pbkdf2
    #    (10^10 derrubava com OverflowError cru; 10^9 travava ~2 min)
    iters = kdf.get("iter")
    if not isinstance(iters, int) or isinstance(iters, bool):
        raise ArchiveError(f"kdf.iter inválido: {iters!r} (esperado inteiro)",
                           codigo="ERR_KDF")
    if not (KDF_ITER_MIN <= iters <= KDF_ITER_MAX):
        raise ArchiveError(
            f"kdf.iter fora do intervalo permitido "
            f"[{KDF_ITER_MIN}, {KDF_ITER_MAX}]: {iters}", codigo="ERR_KDF")

    # 2) salt: string base64 de tamanho aceito (também evita pbkdf2
    #    com salt gigante — cada iteração rehashia o salt)
    salt_b64 = kdf.get("salt")
    if not isinstance(salt_b64, str) or not (16 <= len(salt_b64) <= 128):
        raise ArchiveError(
            f"kdf.salt inválido: {type(salt_b64).__name__} "
            f"com {len(salt_b64) if isinstance(salt_b64, str) else '-'} chars",
            codigo="ERR_KDF")
    try:
        salt = base64.b64decode(salt_b64, validate=True)
    except (ValueError, TypeError) as e:
        raise ArchiveError(f"kdf.salt não é base64 válido: {e}",
                           codigo="ERR_KDF")
    if not (SALT_LEN_MIN <= len(salt) <= SALT_LEN_MAX):
        raise ArchiveError(
            f"kdf.salt fora do tamanho aceito "
            f"[{SALT_LEN_MIN}, {SALT_LEN_MAX}] B: {len(salt)} B",
            codigo="ERR_KDF")

    try:
        key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"),
                                  salt, iters)
    except (OverflowError, ValueError) as e:
        raise ArchiveError(f"falha no KDF: {e}", codigo="ERR_KDF")
    expect = _mac_b64(key, header, index_bytes)
    try:
        igual = hmac.compare_digest(expect, header["mac"])
    except TypeError:
        # mac não-ASCII: compare_digest levantaria TypeError cru
        igual = False
    if not igual:
        raise ArchiveError("MAC inválido: header/índice adulterados "
                           "ou passphrase errada", codigo="ERR_MAC")


def _hash_out(payload: bytes, codec: str) -> str:
    """sha256 do conteúdo efetivo do bloco, via sink (sem cópia em RAM)."""
    h = hashlib.sha256()
    router.decompress(payload, codec, sink=h.update)
    return h.hexdigest()


# ----------------------------------------------------------------- pack
def pack(input_dir: str | Path, out_path: str | Path, mode: str = "fovea",
         passphrase: str | None = None, embed: str = "auto",
         target_ssim: float | None = None,
         ssim_scale: str = "full") -> dict:
    if mode not in ("fidel", "fovea"):
        raise ArchiveError("mode deve ser 'fidel' ou 'fovea'")
    if target_ssim is not None:
        if mode != "fovea":
            raise ArchiveError("target_ssim exige mode 'fovea'")
        if not 0.5 <= target_ssim <= 0.999:
            raise ArchiveError("target_ssim fora do intervalo [0.5, 0.999]")
        if ssim_scale not in ("full", "1024"):
            raise ArchiveError("ssim_scale deve ser 'full' ou '1024'")
        # dependência do modo: SEM ela o pack guardaria tudo em store
        # sem avisar (falha silenciosa apontada na auditoria v1.17)
        try:
            import skimage.metrics  # noqa: F401
        except ImportError as e:
            raise ArchiveError(
                "--target-ssim exige scikit-image "
                "(pip install scikit-image)") from e
    if embed not in ("auto", "hash", "minilm"):
        raise ArchiveError("embed deve ser 'auto', 'hash' ou 'minilm'")
    # modo auto: MiniLM só se já está no cache (nunca baixa — fix v1.16);
    # 'minilm' explícito baixa agora; 'hash' força o backend v1
    if embed == "minilm":
        from . import embed as _emb
        if not _emb.ensure_minilm():
            raise ArchiveError(
                "minilm-l6-v2 indisponível (sem cache e download falhou)",
                codigo="ERR_EMBED")
        model_sel = _emb.MINILM_MODEL
    elif embed == "hash":
        from .embed import HASH_MODEL
        model_sel = HASH_MODEL
    else:  # auto — MiniLM só se já está no cache; nunca baixa
        model_sel = None          # build_index resolve current_model()
    root = Path(input_dir).resolve()
    out = Path(out_path)

    # varredura sem seguir symlinks (evita exfiltração de arquivos do sistema)
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames
                             if not Path(dirpath, d).is_symlink())
        for fn in sorted(filenames):
            p = Path(dirpath, fn)
            if p.is_symlink():
                continue
            if p.is_file():
                files.append(p)
    files.sort()
    if not files:
        raise ArchiveError(f"nenhum arquivo real em {root} "
                           "(symlinks são ignorados)")

    blocks: list[dict] = []
    total_in = 0
    for i, p in enumerate(files, 1):
        data = p.read_bytes()
        r = router.route(p, data, mode, target_ssim=target_ssim,
                         ssim_scale=ssim_scale)
        total_in += len(data)
        blocks.append({
            "id": i,
            "path": p.relative_to(root).as_posix(),
            "ext": p.suffix.lower(),
            "usize": len(data),
            "csize": len(r.payload),
            "codec": r.codec,
            "mtime": p.stat().st_mtime,
            "text": r.text,
            "meta": r.meta,
            "sha256": hashlib.sha256(data).hexdigest(),
            # conteúdo efetivo do bloco (== original, exceto imagens
            # re-encodificadas pelo modo fóvea) — hash incremental via
            # sink, sem materializar a saída em memória
            "sha256_out": _hash_out(r.payload, r.codec),
            "proc_ms": round(r.elapsed_ms, 2),
            "_payload": r.payload,
        })

    # offsets relativos à região de blocos (independem do tamanho do header)
    rel = 0
    for b in blocks:
        b["off"] = rel
        rel += b["csize"]

    tmp_idx = out.with_suffix(out.suffix + ".idx.tmp")
    indexer.build_index(tmp_idx, blocks, root, mode, embed_model=model_sel)
    index_bytes = tmp_idx.read_bytes()
    tmp_idx.unlink()

    header = {
        "version": 1,
        "mode": mode,
        # campo EXTRA (aceito pela §2): variante uniforme do fovea
        # (q por imagem buscado até o SSIM alvo) — ausente = focus
        **({"fovea": {"policy": "uniform", "target_ssim": target_ssim,
                      "ssim_scale": ssim_scale}}
           if target_ssim is not None else {}),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "file_count": len(blocks),
        "index_len": len(index_bytes),
        "total_usize": total_in,
        "total_csize": sum(b["csize"] for b in blocks),
        "blocks": [
            {k: b[k] for k in ("id", "path", "ext", "off", "csize", "usize",
                               "codec", "mtime", "sha256", "sha256_out",
                               "meta", "proc_ms")}
            for b in blocks
        ],
    }

    if passphrase:
        salt = os.urandom(16)
        header["kdf"] = {
            "algo": "pbkdf2-sha256",
            "iter": PBKDF2_ITER,
            "salt": base64.b64encode(salt).decode("ascii"),
        }
        key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"),
                                  salt, PBKDF2_ITER)
        header["mac"] = _mac_b64(key, header, index_bytes)

    hj = json.dumps(header, ensure_ascii=False).encode("utf-8")

    with open(out, "wb") as f:
        f.write(MAGIC)
        f.write(struct.pack("<I", len(hj)))
        f.write(hj)
        f.write(struct.pack("<I", len(index_bytes)))
        f.write(index_bytes)
        for b in blocks:
            f.write(b["_payload"])

    return {
        "out": str(out),
        "files": len(blocks),
        "mode": mode,
        "protected": bool(passphrase),
        "input_bytes": total_in,
        "payload_bytes": header["total_csize"],
        "index_bytes": len(index_bytes),
        "archive_bytes": out.stat().st_size,
        # imagens que degradaram p/ store no modo uniform (auditoria
        # v1.17: falha silenciosa — agora o resumo avisa)
        "uniform_errors": sum(
            1 for b in blocks
            if (b.get("meta") or {}).get("uniform_error")),
    }


# ---------------------------------------------------------------- leitura
def _read_header(fp, fsize: int) -> tuple[dict, int]:
    if fsize < 12:
        raise ArchiveError("arquivo truncado", codigo="ERR_TRUNC")
    if fp.read(8) != MAGIC:
        raise ArchiveError("não é um arquivo .seuformato válido",
                           codigo="ERR_MAGIC")
    (hlen,) = struct.unpack("<I", fp.read(4))
    if hlen > min(MAX_HEADER, fsize - 12):
        raise ArchiveError(f"header suspeito: {hlen} bytes "
                           "(limite ou arquivo truncado)",
                           codigo="ERR_HEADER")
    raw = fp.read(hlen)
    if len(raw) != hlen:
        raise ArchiveError("header truncado", codigo="ERR_TRUNC")
    try:
        header = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ArchiveError(f"header corrompido: {e}",
                           codigo="ERR_HEADER") from e
    if not isinstance(header, dict):
        raise ArchiveError("header inválido (sem tabela de blocos)",
                           codigo="ERR_HEADER")
    # contrato v1.0: TODOS os campos obrigatórios com os tipos certos —
    # campo ausente/errado ⇒ ERR_HEADER (nunca KeyError/AttributeError
    # cru — lacuna da auditoria independente); path duplicado ⇒ ERR_DUP.
    # A validação estrutural acontece ANTES do MAC (header = dado não
    # confiável até a verificação de autenticidade).
    for k in ("version", "mode", "created_at", "file_count", "index_len",
              "total_usize", "total_csize", "blocks"):
        if k not in header:
            raise ArchiveError(f"header sem o campo obrigatório {k!r}",
                               codigo="ERR_HEADER")
    if not isinstance(header["version"], int) \
            or isinstance(header["version"], bool):
        raise ArchiveError("version inválido", codigo="ERR_HEADER")
    if header["version"] != 1:
        raise ArchiveError("versão não suportada", codigo="ERR_VERSION")
    if not isinstance(header["mode"], str) \
            or header["mode"] not in ("fidel", "fovea"):
        raise ArchiveError("modo desconhecido", codigo="ERR_HEADER")
    if not isinstance(header["created_at"], str):
        raise ArchiveError("created_at inválido", codigo="ERR_HEADER")
    for k in ("file_count", "index_len", "total_usize", "total_csize"):
        v = header[k]
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise ArchiveError(f"{k} inválido", codigo="ERR_HEADER")
    if not isinstance(header["blocks"], list):
        raise ArchiveError("header inválido (sem tabela de blocos)",
                           codigo="ERR_HEADER")
    if header["file_count"] != len(header["blocks"]):
        raise ArchiveError("file_count não bate com a lista de blocos",
                           codigo="ERR_HEADER")
    _hex = set("0123456789abcdef")
    seen: set = set()
    for b in header["blocks"]:
        if not isinstance(b, dict):
            raise ArchiveError("bloco inválido (não é objeto)",
                               codigo="ERR_HEADER")
        for k in ("id", "path", "ext", "off", "csize", "usize", "codec",
                  "mtime", "sha256", "sha256_out", "meta", "proc_ms"):
            if k not in b:
                raise ArchiveError(
                    f"bloco sem o campo obrigatório {k!r}: "
                    f"{b.get('path')!r}", codigo="ERR_HEADER")
        p = b["path"]
        if not isinstance(p, str) or not p or "\0" in p \
                or p.startswith("/") or ".." in p.split("/"):
            raise ArchiveError(f"path inválido no bloco: {p!r}",
                               codigo="ERR_HEADER")
        if p in seen:
            raise ArchiveError(f"path duplicado no header: {p!r}",
                               codigo="ERR_DUP")
        seen.add(p)
        for k in ("off", "csize", "usize"):
            v = b[k]
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ArchiveError(f"bloco inválido: {p}",
                                   codigo="ERR_HEADER")
        if not isinstance(b["id"], int) or isinstance(b["id"], bool) \
                or b["id"] < 1:
            raise ArchiveError(f"id inválido no bloco {p!r}",
                               codigo="ERR_HEADER")
        if not isinstance(b["ext"], str):
            raise ArchiveError(f"ext inválido no bloco {p!r}",
                               codigo="ERR_HEADER")
        if not isinstance(b["codec"], str) \
                or b["codec"] not in ("zstd", "store", "avif", "jpeg"):
            raise ArchiveError(f"codec desconhecido no bloco {p!r}",
                               codigo="ERR_HEADER")
        if not isinstance(b["mtime"], (int, float)) \
                or isinstance(b["mtime"], bool) \
                or not isinstance(b["proc_ms"], (int, float)) \
                or isinstance(b["proc_ms"], bool):
            raise ArchiveError(f"mtime/proc_ms inválido no bloco {p!r}",
                               codigo="ERR_HEADER")
        if not isinstance(b["meta"], dict):
            raise ArchiveError(f"meta inválido no bloco {p!r}",
                               codigo="ERR_HEADER")
        for k in ("sha256", "sha256_out"):
            v = b[k]
            if not isinstance(v, str) or len(v) != 64 \
                    or not _hex.issuperset(v):
                raise ArchiveError(f"{k} inválido no bloco {p!r}",
                                   codigo="ERR_HEADER")
    return header, fp.tell()


def _validate_blocks(header: dict, blocks_start: int, fsize: int) -> None:
    region = fsize - blocks_start
    if region < 0:
        raise ArchiveError("arquivo truncado (antes dos blocos)",
                           codigo="ERR_TRUNC")
    for b in header["blocks"]:
        path = b.get("path", "?")
        off, csize, usize = b.get("off"), b.get("csize"), b.get("usize")
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0
                   for v in (off, csize, usize)):
            raise ArchiveError(f"bloco inválido: {path}",
                               codigo="ERR_BLOCK")
        if off + csize > region:
            raise ArchiveError(f"bloco fora do arquivo: {path}",
                               codigo="ERR_BLOCK")
        codec = b.get("codec")
        if codec in ("store", "avif", "jpeg") and csize > usize:
            raise ArchiveError(f"csize > usize no bloco {path}",
                               codigo="ERR_BLOCK")
        if codec == "zstd" and csize > usize + 65536:
            raise ArchiveError(f"csize suspeito no bloco {path}",
                               codigo="ERR_BLOCK")


def is_protected(path: str | Path) -> bool | None:
    """True se o header tem MAC, False se não tem, None se ilegível.
    Lê só o header (para a CLI avisar de pacotes não autenticados)."""
    try:
        with open(path, "rb") as fp:
            header, _ = _read_header(fp, os.fstat(fp.fileno()).st_size)
        return "mac" in header
    except Exception:
        return None


def open_archive(path: str | Path, passphrase: str | None = None):
    fp = open(path, "rb")
    try:
        fsize = os.fstat(fp.fileno()).st_size
        header, pos = _read_header(fp, fsize)
        if pos + 4 > fsize:
            raise ArchiveError("arquivo truncado (índice)",
                               codigo="ERR_TRUNC")
        (ilen,) = struct.unpack("<I", fp.read(4))
        if ilen > fsize - pos - 4:
            raise ArchiveError(f"índice suspeito: {ilen} bytes",
                               codigo="ERR_INDEX")
        index_bytes = fp.read(ilen)
        if len(index_bytes) != ilen:
            raise ArchiveError("arquivo truncado (índice)",
                               codigo="ERR_TRUNC")

        # contrato v1.0 §2: index_len do header é o ilen do layout
        if header["index_len"] != ilen:
            raise ArchiveError(
                f"index_len ({header['index_len']}) não bate com o "
                f"ilen do layout ({ilen})", codigo="ERR_HEADER")

        _verify_mac(header, index_bytes, passphrase)

        blocks_start = pos + 4 + ilen
        _validate_blocks(header, blocks_start, fsize)

        try:
            db, tmp = indexer.open_index(index_bytes)
        except Exception as e:
            # QUALQUER falha na abertura do índice vira ERR_INDEX —
            # inclui UnicodeDecodeError do SQLite lendo schema
            # corrompido (bug da auditoria v1.10: não é sqlite3.Error
            # e escapava como exceção crua)
            fp.close()
            raise ArchiveError(f"índice SQLite inválido: {e}",
                               codigo="ERR_INDEX") from e
    except Exception:
        fp.close()
        raise
    return fp, header, db, tmp, blocks_start


def close_archive(state) -> None:
    fp, _h, db, tmp, _s = state
    fp.close()
    db.close()
    try:
        os.unlink(tmp)
    except OSError:
        pass


# ----------------------------------------------------------------- peek
def peek(path: str | Path, passphrase: str | None = None) -> dict:
    st = open_archive(path, passphrase)
    try:
        fp, h, db, _tmp, _s = st
        timeline = db.execute(
            "SELECT date(mtime, 'unixepoch', 'localtime') d, COUNT(*), SUM(size)"
            " FROM files GROUP BY d ORDER BY d").fetchall()
        exts = db.execute(
            "SELECT ext, COUNT(*), SUM(size) FROM files GROUP BY ext"
            " ORDER BY 2 DESC LIMIT 8").fetchall()
        edges = db.execute("SELECT kind, COUNT(*) FROM edges GROUP BY kind").fetchall()
        codecs = db.execute(
            "SELECT codec, COUNT(*), SUM(csize) FROM files GROUP BY codec").fetchall()
        return {
            "mode": h["mode"],
            "created_at": h["created_at"],
            "protected": "mac" in h,
            "files": h["file_count"],
            "input_bytes": h["total_usize"],
            "payload_bytes": h["total_csize"],
            "index_bytes": h["index_len"],
            "archive_bytes": Path(path).stat().st_size,
            "timeline": timeline,
            "extensions": exts,
            "edges": edges,
            "codecs": codecs,
            "index_ms": db.execute("SELECT v FROM meta WHERE k='index_ms'").fetchone(),
            # v1.17: backend de embeddings (§4.2) + variante uniforme
            "embed_model": (db.execute(
                "SELECT v FROM meta WHERE k='embed_model'").fetchone()
                or [None])[0],
            "fovea": h.get("fovea"),
        }
    finally:
        close_archive(st)


# --------------------------------------------------------------- search
def search(path: str | Path, query: str, limit: int = 10,
           semantic: bool = False, passphrase: str | None = None) -> list[dict]:
    st = open_archive(path, passphrase)
    try:
        _fp, _h, db, _tmp, _s = st
        if semantic:
            from .embed import HASH_MODEL, embed
            import sqlite_vec
            # backend do PRÓPRIO índice (FORMATO_V1 §4.2): ausência da
            # chave = blake2b-unigram-v1 (índices pré-v1.14)
            row = db.execute(
                "SELECT v FROM meta WHERE k='embed_model'").fetchone()
            model = row[0] if row else HASH_MODEL
            try:
                # leitura NUNCA baixa: ausente ⇒ sinal, vira ERR_EMBED
                qv = sqlite_vec.serialize_float32(embed(query, model=model))
            except RuntimeError as e:
                raise ArchiveError(str(e), codigo="ERR_EMBED") from e
            rows = db.execute(
                "SELECT f.path, f.ext, f.size, f.codec, e.distance"
                " FROM embeddings e JOIN files f ON f.id = e.rowid"
                " WHERE e.embedding MATCH ? AND k = ? ORDER BY e.distance",
                (qv, limit),
            ).fetchall()
            return [{"path": r[0], "ext": r[1], "size": r[2], "codec": r[3],
                     "distance": round(r[4], 4), "how": "semantic"} for r in rows]

        expr = indexer.fts_query(query)
        if not expr:
            return []
        rows = db.execute(
            "SELECT f.path, f.ext, f.size, f.codec,"
            " snippet(files_fts, 1, '[', ']', '…', 14), bm25(files_fts)"
            " FROM files_fts JOIN files f ON f.id = files_fts.rowid"
            " WHERE files_fts MATCH ? ORDER BY bm25(files_fts) LIMIT ?",
            (expr, limit),
        ).fetchall()
        return [{"path": r[0], "ext": r[1], "size": r[2], "codec": r[3],
                 "snippet": r[4], "score": round(r[5], 3), "how": "fts5"}
                for r in rows]
    finally:
        close_archive(st)


# --------------------------------------------------------------- extract
def _match_member(blocks: list[dict], member: str) -> list[dict]:
    member = member.replace("\\", "/").lstrip("/")
    for b in blocks:                      # 1) caminho exato
        if b["path"] == member:
            return [b]
    suf = [b for b in blocks              # 2) sufixo na fronteira de diretório
           if b["path"].endswith("/" + member)]
    if suf:
        return suf
    return [b for b in blocks             # 3) substring (último recurso)
            if member in b["path"]]


DEFAULT_MAX_SIZE = 8 << 30
"""Teto padrão de `usize` por bloco na extração (8 GiB, v1.6).
Pacotes sem MAC têm o `usize` forjável — sem este corte, um bloco
pequeno poderia consumir disco arbitrário. `max_size=0` desliga."""


class _BlockReader:
    """File-like limitado aos bytes do bloco — o decoder lê do arquivo
    em janela, sem carregar o bloco inteiro em RAM."""
    __slots__ = ("_fp", "_left")

    def __init__(self, fp, limit: int):
        self._fp = fp
        self._left = limit

    def read(self, n: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        if n is None or n < 0:
            n = self._left
        n = min(n, self._left)
        chunk = self._fp.read(n)
        self._left -= len(chunk)
        return chunk


def extract(path: str | Path, member: str, dest: str | Path | None = None,
            passphrase: str | None = None,
            max_size: int | None = None) -> Path:
    """Extração cirúrgica ATÔMICA EM STREAMING (v1.8):

    * grava em temporário de nome ALEATÓRIO (`.nome.part` via
      `mkstemp` + `O_EXCL`) no mesmo diretório e só faz `os.replace`
      depois do sha256 confirmar — uma extração que FALHA nunca toca
      (nem apaga) um arquivo que já existia no destino, e o nome
      previsível `.part` não é seguido como symlink nem destrói um
      arquivo `.part` pré-existente do usuário;
    * se o destino já existe, modo/uid/gid são **preservados** no
      temporário antes do `replace` (não afrouxa 0600 → 0644 em
      silêncio); destino que é **symlink é substituído** pelo arquivo
      novo (o alvo não é tocado); destino que é **diretório** →
      `ArchiveError` antes de escrever;
    * frames zstd são lidos do arquivo via janela (RAM ≈ janela, não o
      bloco inteiro); store/avif copiam em pedaços de 1 MiB;
    * sha256 incremental durante a escrita;
    * `max_size`: `None` → teto padrão de 8 GiB; `0` → sem teto.
    """
    st = open_archive(path, passphrase)
    try:
        fp, h, _db, _tmp, blocks_start = st
        match = _match_member(h["blocks"], member)
        if not match:
            raise ArchiveError(f"membro não encontrado: {member}",
                               codigo="ERR_NOT_FOUND")
        if len(match) > 1:
            raise ArchiveError("membro ambíguo, use o caminho completo:\n  "
                               + "\n  ".join(m["path"] for m in match),
                               codigo="ERR_AMBIGUOUS")
        b = match[0]
        if max_size is None:
            max_size = DEFAULT_MAX_SIZE
        if max_size > 0 and b["usize"] > max_size:
            raise ArchiveError(
                f"bloco {b['path']} declara {b['usize']} B > "
                f"max-size {max_size} B — recusado "
                "(max_size=0 desliga o teto)", codigo="ERR_SIZE")
        want = b["sha256_out"]
        out = Path(dest) if dest else Path(Path(b["path"]).name)
        if out.is_dir():
            # antes de qualquer escrita; o os.replace daria um
            # IsADirectoryError cru citando o temporário aleatório
            raise ArchiveError(f"destino é um diretório: {out}",
                               codigo="ERR_DEST")
        out.parent.mkdir(parents=True, exist_ok=True)
        # temporário de nome ALEATÓRIO com O_EXCL (v1.7): um `.part` de
        # nome previsível seria seguido como symlink (sobrescrevia o
        # arquivo-alvo) ou destruiria um `.part` pré-existente do usuário
        fd, part = tempfile.mkstemp(dir=out.parent, prefix="." + out.name,
                                    suffix=".part")
        hasher = hashlib.sha256()
        fp.seek(blocks_start + b["off"])

        try:
            # mkstemp cria 0600; devolve as permissões que `open` daria
            um = os.umask(0)
            os.umask(um)
            os.chmod(part, 0o666 & ~um)
            with os.fdopen(fd, "wb") as fo:
                fd = -1                    # fd passa a ser do fdopen
                def sink(chunk: bytes) -> None:
                    fo.write(chunk)
                    hasher.update(chunk)

                if b["codec"] == "zstd":
                    reader = _BlockReader(fp, b["csize"])
                    try:
                        router.decompress(reader, "zstd", b["usize"],
                                          sink=sink, src_len=b["csize"])
                    except ArchiveError:
                        raise
                    except router.CodecError as e:
                        # código estável do contrato v1 (§7); a mensagem
                        # é a do decoder em pt-BR
                        raise ArchiveError(str(e), codigo=e.codigo) from e
                    except ValueError as e:
                        raise ArchiveError(
                            f"falha ao descomprimir {b['path']}: {e}",
                            codigo="ERR_CODEC") from e
                else:
                    # store/avif/jpeg: cópia em pedaços de 1 MiB
                    left = b["csize"]
                    while left > 0:
                        chunk = fp.read(min(1 << 20, left))
                        if not chunk:
                            raise ArchiveError(f"bloco truncado: {b['path']}",
                                               codigo="ERR_TRUNC")
                        sink(chunk)
                        left -= len(chunk)
            if hasher.hexdigest() != want:
                raise ArchiveError("falha de integridade (sha256)",
                                   codigo="ERR_SHA256")
            # preserva modo/uid/gid do destino existente (o `open("wb")`
            # antigo mantinha o modo — ex.: 0600; afrouxar em silêncio
            # é efeito de segurança, v1.8)
            try:
                stt = os.stat(out)      # segue symlink: modo do alvo
            except OSError:
                stt = None
            if stt is not None:
                os.chmod(part, stat.S_IMODE(stt.st_mode))
                try:
                    os.chown(part, stt.st_uid, stt.st_gid)
                except OSError:
                    pass                # non-root não muda owner
            try:
                os.replace(part, out)   # atômico no mesmo diretório
            except OSError as e:
                raise ArchiveError(
                    f"não foi possível gravar em {out.name}: {e}",
                    codigo="ERR_WRITE") from e
        except BaseException:
            if fd >= 0:
                os.close(fd)        # fdopen nunca chegou a assumir
            try:
                os.unlink(part)     # só o temporário; destino intacto
            except OSError:
                pass
            raise
        return out
    finally:
        close_archive(st)


# ---------------------------------------------------------------- graph
def graph(path: str | Path, limit: int = 50,
          passphrase: str | None = None) -> list[tuple]:
    st = open_archive(path, passphrase)
    try:
        _fp, _h, db, _tmp, _s = st
        return db.execute(
            "SELECT e.kind, a.path, b.path FROM edges e"
            " JOIN files a ON a.id = e.src JOIN files b ON b.id = e.dst"
            " ORDER BY e.kind LIMIT ?", (limit,)).fetchall()
    finally:
        close_archive(st)


def timeline(path: str | Path, passphrase: str | None = None) -> list[tuple]:
    st = open_archive(path, passphrase)
    try:
        _fp, _h, db, _tmp, _s = st
        return db.execute(
            "SELECT date(mtime,'unixepoch','localtime'), path, ext, size, codec"
            " FROM files ORDER BY mtime").fetchall()
    finally:
        close_archive(st)
