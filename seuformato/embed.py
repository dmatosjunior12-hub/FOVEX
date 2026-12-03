"""Embeddings locais — Camada #4 (Arquivos Vivos).

Dois backends com a MESMA assinatura `embed(text) -> list[float]`
(384-d, L2-normalizado) — a estrutura do índice não muda (FORMATO_V1
§4.1); o backend é identificado por `meta.embed_model` (§4.2):

* ``blake2b-unigram-v1`` — hashing trick do POC (unigramas+bigramas
  hashidos). Determinístico, µs, zero dependências, SEM sinônimos.
  É o backend dos índices pré-v1.14 (chave ausente = este) e o
  fallback quando o ONNX não está disponível.
* ``minilm-l6-v2`` — all-MiniLM-L6-v2 via ONNX (fastembed, ~25 MB
  int8). Inferência ~7 ms, sinônimos de verdade.

Política de rede (fix v1.16 — a1ª chamada travava ~40 s offline):
o modo ``auto`` só usa o MiniLM se ele **já está no cache** — nunca
tenta baixar. Quer download explícito: ``ensure_minilm()`` (pack
``--embed minilm``). Leitura/search NUNCA baixa: backend pedido e
ausente ⇒ o container converte em ``ArchiveError(ERR_EMBED)``.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

DIM = 384
HASH_MODEL = "blake2b-unigram-v1"
MINILM_MODEL = "minilm-l6-v2"
# alias suportado pelo TextEmbedding; ele baixa o repo Qdrant por baixo
FASTEMBED_NAME = "sentence-transformers/all-MiniLM-L6-v2"
CACHE_REPO = "models--Qdrant--all-MiniLM-L6-v2-onnx"  # layout do cache

_TOKEN = re.compile(r"[a-z0-9À-ÿ]+", re.I)

# lazy: modelo ONNX carrega uma vez e fica em RAM (~100 MB)
_minilm = None
_minilm_tried = False


# ------------------------------------------------------------ hashing v1
def _hashing_embed(text: str, dim: int = DIM) -> list[float]:
    vec = [0.0] * dim
    tokens = _TOKEN.findall(text.lower())
    feats = tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:])]
    for f in feats:
        h = hashlib.blake2b(f.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % dim
        vec[idx] += 1.0 if h[4] & 1 else -1.0
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


# ------------------------------------------------------------- MiniLM v2
def _cache_dir() -> Path:
    # duradouro: o default do fastembed é o tmp, que limpa entre
    # sessões e rebaixava o modelo sempre (v1.17)
    d = os.environ.get("FASTEMBED_CACHE_PATH") or str(
        Path.home() / ".cache" / "seuformato" / "fastembed")
    return Path(d)


def _model_cached() -> bool:
    """Arquivos do ONNX no cache? SEM tocar na rede."""
    base = _cache_dir() / CACHE_REPO
    try:
        return any(base.glob("snapshots/*/model.onnx"))
    except OSError:
        return False


def _minilm_backend(*, download: bool = False):
    """Sessão ONNX carregada, ou None.

    ``download=False`` (auto/leitura): só instancia se já está no
    cache — zero rede, nunca trava em retentativas do HF.
    ``download=True`` (explícito): baixa se faltar; falha ⇒ None.
    """
    global _minilm, _minilm_tried
    if _minilm is not None:
        return _minilm
    if not download and not _model_cached():
        return None                      # offline: nem tenta (não marca)
    if _minilm_tried:
        return None                      # já tentou e falhou
    try:
        # aponta o fastembed p/ o cache duradouro (se o usuário não
        # definir a env) — senão ele usa o tmp e o modelo some
        os.environ.setdefault("FASTEMBED_CACHE_PATH", str(_cache_dir()))
        from fastembed import TextEmbedding
        _minilm = TextEmbedding(FASTEMBED_NAME)
    except Exception:
        _minilm = None
    _minilm_tried = True
    return _minilm


def minilm_available() -> bool:
    """Disponível SEM rede (cache presente + carga local OK)."""
    return _minilm_backend() is not None


def ensure_minilm() -> bool:
    """Garante o modelo (baixa se faltar) — uso EXPLÍCITO do pack."""
    return _minilm_backend(download=True) is not None


def current_model() -> str:
    """Backend do modo auto: MiniLM só se já está no cache (sem rede)."""
    return MINILM_MODEL if minilm_available() else HASH_MODEL


def _minilm_embed(text: str) -> list[float]:
    m = _minilm_backend()
    if m is None:
        raise RuntimeError("minilm-l6-v2 indisponível")
    vec = [float(x) for x in list(m.embed([text]))[0]]
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


# -------------------------------------------------------------- API pública
def embed(text: str, model: str | None = None, *,
          allow_download: bool = False) -> list[float]:
    """Vetor384-d. `model` None = modo auto (cache → MiniLM, senão v1)."""
    m = model or current_model()
    if m == MINILM_MODEL:
        if not _minilm_backend(download=allow_download):
            # container converte em ArchiveError(ERR_EMBED); aqui é só
            # o sinal (embed.py não importa container — circular)
            raise RuntimeError(
                "índice usa minilm-l6-v2 mas o modelo não está no cache "
                "(pack --embed minilm para baixar; leitura não baixa)")
        return _minilm_embed(text)
    # desconhecido ou v1 => hashing (contrato: ausência = v1)
    return _hashing_embed(text)
