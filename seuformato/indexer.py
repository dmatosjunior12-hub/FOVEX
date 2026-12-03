"""Índice embutido — Camada #4 (Arquivos Vivos).

Gera um banco SQLite compacto que vai DENTRO do cabeçalho do .seuformato:

  * files      — tabela de arquivos (caminho, bloco, tamanho, metadados)
  * files_fts  — FTS5 para busca por palavra-chave em milissegundos
  * edges      — grafo portátil (mesmo dia / mesmo GPS / mesmo CPF-CNPJ)
  * embeddings — sqlite-vec (vec0, float[384]) para busca semântica kNN
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import sqlite_vec

from .embed import embed, current_model

CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
CNPJ_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")

# Teto de texto por arquivo no índice (observação da auditoria v1.3:
# um log de 8,8 MB enchia a coluna text/FTS5 e o índice ficava maior
# que os blocos). 32 KiB cobrem busca no corpo da maioria dos docs;
# o corte é sinalizado em meta.index_text_truncated.
INDEX_TEXT_MAX = 32 * 1024

SCHEMA = """
CREATE TABLE files (
  id        INTEGER PRIMARY KEY,
  path      TEXT UNIQUE NOT NULL,
  block_id  INTEGER NOT NULL,
  ext       TEXT,
  size      INTEGER,
  csize     INTEGER,
  codec     TEXT,
  mtime     REAL,
  text      TEXT,
  meta      TEXT
);
CREATE VIRTUAL TABLE files_fts USING fts5(
  path, text, content='files', content_rowid='id', tokenize='porter unicode61'
);
CREATE TABLE edges (
  src INTEGER NOT NULL,
  dst INTEGER NOT NULL,
  kind TEXT NOT NULL
);
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
CREATE VIRTUAL TABLE embeddings USING vec0(embedding float[384], chunk_size=64);
"""


def _star_groups(groups: dict[str, list[int]]) -> list[tuple[int, int, str]]:
    """Conecta cada arquivo ao 'núcleo' do grupo (evita explosão O(n²))."""
    out = []
    for key, ids in groups.items():
        if len(ids) < 2 or not key:
            continue
        core = ids[0]
        for other in ids[1:]:
            out.append((core, other, key))
    return out


def _load_vec(db: sqlite3.Connection) -> None:
    """Carrega sqlite-vec habilitando extensões temporariamente.

    Em SQLite >= ~3.53 / Python 3.13 a extensão vem DESABILITADA e
    `sqlite_vec.load` sem `enable_load_extension(True)` falha com
    "not authorized" (bug bloqueante apontado na auditoria). Em builds
    onde já vem habilitado, o try/except é inofensivo.
    """
    enabled = False
    try:
        db.enable_load_extension(True)
        enabled = True
    except (AttributeError, sqlite3.NotSupportedError, sqlite3.OperationalError):
        pass
    try:
        sqlite_vec.load(conn=db)
    finally:
        if enabled:
            try:
                db.enable_load_extension(False)
            except sqlite3.Error:
                pass


def build_index(db_path: Path, blocks: list[dict], root: Path,
                mode: str, extra_meta: dict | None = None,
                embed_model: str | None = None) -> None:
    t0 = time.perf_counter()
    db_path.unlink(missing_ok=True)
    db = sqlite3.connect(db_path)
    _load_vec(db)
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.executescript(SCHEMA)

    # backend de embeddings desta leva (FORMATO_V1 §4.2): fixo pelo
    # pack ('hash'/'minilm') ou resolvido no modo auto (cache → MiniLM,
    # senão v1) — gravado p/ o search usar na consulta; índice sem a
    # chave = blake2b-unigram-v1 (pré-v1.14)
    model = embed_model or current_model()

    by_day: dict[str, list[int]] = {}
    by_gps: dict[str, list[int]] = {}
    by_doc: dict[str, list[int]] = {}

    for b in blocks:
        mtime = b["mtime"]
        meta = dict(b.get("meta") or {})
        text = b.get("text", "")
        if len(text) > INDEX_TEXT_MAX:
            text = text[:INDEX_TEXT_MAX]
            meta["index_text_truncated"] = True
        db.execute(
            "INSERT INTO files(id,path,block_id,ext,size,csize,codec,mtime,text,meta)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (b["id"], b["path"], b["id"], b["ext"], b["usize"], b["csize"],
             b["codec"], mtime, text, json.dumps(meta, ensure_ascii=False)),
        )
        db.execute(
            "INSERT INTO files_fts(rowid, path, text) VALUES (?,?,?)",
            (b["id"], b["path"], text),
        )
        # embeddings384-d: MiniLM se disponível, senão hashing v1
        # (o id fica em meta.embed_model — ver §4.2 do formato)
        doc = f"{b['path']} {text[:4000]}"
        db.execute(
            "INSERT INTO embeddings(rowid, embedding) VALUES (?, ?)",
            (b["id"], sqlite_vec.serialize_float32(embed(doc, model=model))),
        )

        bid = b["id"]
        by_day.setdefault(time.strftime("%Y-%m-%d", time.localtime(mtime)), []).append(bid)
        if gps := meta.get("gps"):
            by_gps.setdefault(f"{gps[0]:.3f},{gps[1]:.3f}", []).append(bid)
        text = b.get("text", "")
        for doc_id in set(CPF_RE.findall(text) + CNPJ_RE.findall(text)):
            by_doc.setdefault(doc_id, []).append(bid)

    edges = []
    edges += _star_groups({f"same_day:{k}": v for k, v in by_day.items()})
    edges += _star_groups({f"same_gps:{k}": v for k, v in by_gps.items()})
    edges += _star_groups({f"same_doc:{k}": v for k, v in by_doc.items()})
    db.executemany("INSERT INTO edges(src,dst,kind) VALUES (?,?,?)", edges)

    # NOTE: nunca gravar o caminho absoluto de quem empacotou (vazamento)
    kvs = {"mode": mode,
           "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
           "embed_model": model,
           "index_ms": str(int((time.perf_counter() - t0) * 1000))}
    kvs.update(extra_meta or {})
    db.executemany("INSERT INTO meta(k,v) VALUES (?,?)", kvs.items())
    db.commit()
    db.close()


def open_index(index_bytes: bytes):
    """Carrega só o índice (primeiros KB–MB do pacote) num SQLite efêmero."""
    import tempfile, os
    fd, tmp = tempfile.mkstemp(suffix=".seuidx")
    db = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(index_bytes)
        db = sqlite3.connect(tmp)
        _load_vec(db)
        # força a leitura agora: índice corrompido falha aqui (dentro do
        # try), e não depois com fp/index já expostos
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        # contrato v1.0: o índice deve conter o schema completo do
        # formato (§4 da FORMATO_V1.md) — SQLite que abre mas sem as
        # tabelas não é um índice .seuformato; erro vira ERR_INDEX
        faltam = {"files", "files_fts", "edges", "meta", "embeddings"} - {
            r[0] for r in db.execute(
                "SELECT name FROM sqlite_master"
                " WHERE type IN ('table','view')")}
        if faltam:
            raise sqlite3.OperationalError(
                f"tabelas ausentes do schema: {', '.join(sorted(faltam))}")
        return db, tmp
    except Exception:
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def fts_query(q: str) -> str:
    terms = re.findall(r"\w+", q.lower())
    if not terms:
        return ""
    return " OR ".join(f'"{t}"*' for t in terms)
