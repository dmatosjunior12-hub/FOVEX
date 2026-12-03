"""CLI do POC .seuformato."""
from __future__ import annotations

import argparse
import os
import sys

from . import container


def _pw(a) -> str | None:
    return getattr(a, "passphrase", None) or os.environ.get("SEUFMT_PASSPHRASE")


def _warn_if_plain(a) -> None:
    """Avisa (stderr) quando o pacote abre SEM MAC — header/índice sem
    autenticação. Não bloqueia: modo plain continua legítimo."""
    if container.is_protected(getattr(a, "archive", None)) is False:
        print("aviso: pacote SEM MAC — header/índice não autenticados "
              "(proteja no pack com --passphrase)", file=sys.stderr)


def _fmt_bytes(n: int | None) -> str:
    if not n:
        return "0 B"
    x = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if x < 1024 or u == "GB":
            return f"{x:.1f} {u}" if u != "B" else f"{int(x)} B"
        x /= 1024
    return f"{n} B"


def cmd_pack(a):
    r = container.pack(a.input, a.output, mode=a.mode, passphrase=_pw(a),
                       embed=a.embed, target_ssim=a.target_ssim,
                       ssim_scale=a.ssim_scale)
    ratio = r["payload_bytes"] / r["input_bytes"] if r["input_bytes"] else 1
    print(f"✔ empacotado ({r['mode']}{' + MAC' if r['protected'] else ''}) → {r['out']}")
    print(f"  arquivos      : {r['files']}")
    print(f"  entrada       : {_fmt_bytes(r['input_bytes'])}")
    print(f"  blocos        : {_fmt_bytes(r['payload_bytes'])}  ({ratio:.1%})")
    print(f"  índice SQLite : {_fmt_bytes(r['index_bytes'])}")
    print(f"  arquivo final : {_fmt_bytes(r['archive_bytes'])}")
    if r.get("uniform_errors"):
        print(f"  ⚠️  {r['uniform_errors']} imagem(ns) degradaram p/ "
              "store no modo uniform (detalhe em meta.uniform_error)")


def cmd_peek(a):
    _warn_if_plain(a)
    p = container.peek(a.archive, passphrase=_pw(a))
    prot = "sim (HMAC-SHA256)" if p["protected"] else "NÃO (sem autenticação)"
    print(f"Modo: {p['mode']}   criado: {p['created_at']}   "
          f"arquivos: {p['files']}   protegido: {prot}")
    print(f"  entrada : {_fmt_bytes(p['input_bytes'])}")
    print(f"  blocos  : {_fmt_bytes(p['payload_bytes'])}"
          f"  | índice: {_fmt_bytes(p['index_bytes'])}"
          f"  | total: {_fmt_bytes(p['archive_bytes'])}")
    print("  codecs  : " + ", ".join(f"{c}×{n} ({_fmt_bytes(s)})"
                                     for c, n, s in p["codecs"]))
    emb = p.get("embed_model") or "blake2b-unigram-v1 (v1, sem chave)"
    print(f"  embeddings: {emb}")
    if p.get("fovea"):
        fp = p["fovea"]
        print(f"  fovea   : policy={fp.get('policy')} "
              f"target_ssim={fp.get('target_ssim')} "
              f"ssim_scale={fp.get('ssim_scale', '?')}")
    print("  timeline:")
    for d, n, sz in p["timeline"]:
        print(f"    {d}: {n} arquivo(s), {_fmt_bytes(sz)}")
    print("  extensões: " + ", ".join(f"{e or 'sem ext'}×{n}" for e, n, _ in p["extensions"]))
    if p["edges"]:
        print("  arestas do grafo: " + ", ".join(f"{k}={n}" for k, n in p["edges"]))


def cmd_search(a):
    _warn_if_plain(a)
    rows = container.search(a.archive, a.query, semantic=a.semantic,
                            passphrase=_pw(a))
    if not rows:
        print("sem resultados")
        return
    mode = "semântico (sqlite-vec kNN)" if a.semantic else "palavra-chave (FTS5)"
    print(f"busca {mode}: {a.query!r} → {len(rows)} resultado(s)\n")
    for r in rows:
        line = f"  {r['path']:<46} {_fmt_bytes(r['size']):>9}  {r['codec']}"
        if "distance" in r:
            line += f"  dist={r['distance']}"
        if r.get("snippet"):
            line += f"\n      {r['snippet']}"
        print(line)


def _parse_size(s: str | None) -> int | None:
    if s is None:
        return None                      # aplica o teto padrão (8 GiB)
    m = str(s).strip().upper()
    if m in ("OFF", "NONE", "0", "UNLIMITED", "ILIMITADO"):
        return 0                         # desliga o teto
    mult = 1
    for suffix, mlt in (("GB", 1 << 30), ("G", 1 << 30),
                        ("MB", 1 << 20), ("M", 1 << 20),
                        ("KB", 1 << 10), ("K", 1 << 10)):
        if m.endswith(suffix):
            mult = mlt
            m = m[:-len(suffix)]
            break
    try:
        return int(float(m) * mult)
    except ValueError:
        raise SystemExit(f"tamanho inválido: {s!r} (ex.: 100MB, 2GB, 512K)")


def cmd_extract(a):
    _warn_if_plain(a)
    out = container.extract(a.archive, a.member, a.output, passphrase=_pw(a),
                            max_size=_parse_size(a.max_size))
    print(f"✔ extraído → {out}  ({_fmt_bytes(out.stat().st_size)})")
    # extensão original do membro pode mentir: o modo fovea grava AVIF
    # com o nome .jpg — avisar evita surpresa no visualizador
    try:
        from PIL import Image as _Im
        if _Im.open(out).format == "AVIF" \
                and out.suffix.lower() in (".jpg", ".jpeg"):
            print("  ⚠️ conteúdo AVIF gravado com o nome .jpg (extensão "
                  "original do membro) — renomeie p/ .avif se o "
                  "visualizador recusar")
    except Exception:
        pass


def cmd_graph(a):
    _warn_if_plain(a)
    rows = container.graph(a.archive, passphrase=_pw(a))
    if not rows:
        print("grafo vazio")
        return
    print(f"{len(rows)} aresta(s):")
    for kind, x, y in rows:
        print(f"  [{kind}]  {x}  ↔  {y}")


def cmd_timeline(a):
    _warn_if_plain(a)
    for d, path, ext, size, codec in container.timeline(
            a.archive, passphrase=_pw(a)):
        print(f"  {d}  {path:<50} {_fmt_bytes(size):>9}  {codec}")


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="seuformato",
        description="POC do formato .seuformato — Fóvea Digital + Arquivos Vivos")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sec = argparse.ArgumentParser(add_help=False)
    sec.add_argument("--passphrase",
                     help="autentica header+índice (ou SEUFMT_PASSPHRASE)")

    p = sub.add_parser("pack", parents=[sec],
                       help="empacotar pasta no formato .seuformato")
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--mode", choices=["fidel", "fovea"], default="fovea")
    p.add_argument("--embed", choices=["auto", "hash", "minilm"],
                   default="auto",
                   help="auto: MiniLM só se no cache (nunca baixa); "
                        "hash: força v1; minilm: baixa se faltar")
    p.add_argument("--target-ssim", type=float, metavar="S",
                   default=None,
                   help="variante uniforme do fovea: AVIF com q por "
                        "imagem até SSIM >= S (ex.: 0.96); só --mode fovea")
    p.add_argument("--ssim-scale", choices=["full", "1024"],
                   default="full",
                   help="full: SSIM cheio ladrilhado (padrão, alvo "
                        "honesto); 1024: luminância reduzida (tamanho "
                        "de tela, mais barata)")
    p.set_defaults(fn=cmd_pack)

    p = sub.add_parser("peek", parents=[sec],
                       help="inspecionar sem descompactar (só header+índice)")
    p.add_argument("archive")
    p.set_defaults(fn=cmd_peek)

    p = sub.add_parser("search", parents=[sec],
                       help="buscar dentro do pacote")
    p.add_argument("archive")
    p.add_argument("query")
    p.add_argument("--semantic", action="store_true",
                   help="busca vetorial (sqlite-vec) em vez de FTS5")
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("extract", parents=[sec],
                       help="extração cirúrgica de 1 arquivo")
    p.add_argument("archive")
    p.add_argument("member")
    p.add_argument("-o", "--output")
    p.add_argument("--max-size", metavar="TAM",
                   help="teto de usize por bloco (padrão 8 GiB; "
                        "ex.: 100MB, 2GB; 'off' desliga)")
    p.set_defaults(fn=cmd_extract)

    p = sub.add_parser("graph", parents=[sec],
                       help="mostrar conexões entre arquivos")
    p.add_argument("archive")
    p.set_defaults(fn=cmd_graph)

    p = sub.add_parser("timeline", parents=[sec],
                       help="linha do tempo do pacote")
    p.add_argument("archive")
    p.set_defaults(fn=cmd_timeline)

    a = ap.parse_args(argv)
    try:
        a.fn(a)
    except container.ArchiveError as e:
        print(f"erro: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
