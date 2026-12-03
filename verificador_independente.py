#!/usr/bin/env python3
"""Segunda implementação do contrato .seuformato v1.0 (FORMATO_V1.md).

Alinhado ao FORMATO_V1.md v1.0 final (§1 v1.11). Escrita SÓ a partir da especificação (não importa `seuformato`).
Dependências: stdlib + `zstandard`.  Lê `vetores/contrato.json` e confere
  * sha256 de cada pacote;
  * extração byte a byte (sha256_out) de todos os membros válidos;
  * recusa dos ataques pelo CÓDIGO (§7), não pela mensagem.
Uso:  python3 verificador_independente.py [pasta_com_vetores]
Também importável:  from verificador_independente import extract, Refuse
"""
from __future__ import annotations
import base64, binascii, hashlib, hmac, json, re, sqlite3, struct, sys
from pathlib import Path
import zstandard as zstd

MAGIC = b"SEUFMT\x01\x00"
ZMAGIC = b"\x28\xb5\x2f\xfd"
CODECS = {"zstd", "store", "avif", "jpeg"}
TABLES = {"files", "files_fts", "edges", "meta", "embeddings"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MIB = 1 << 20
DEFAULT_MAX = 8 << 30


class Refuse(Exception):
    def __init__(self, codigo: str, msg: str = ""):
        super().__init__(f"{codigo}: {msg}")
        self.codigo = codigo


def _isint(v, lo=0) -> bool:
    return type(v) is int and v >= lo


def _isnum(v) -> bool:
    return type(v) in (int, float)


def parse_header(raw: bytes):
    fsize = len(raw)
    # 1. magic
    if fsize < 12:
        raise Refuse("ERR_TRUNC", "fsize < 12")
    if raw[:8] != MAGIC:
        raise Refuse("ERR_MAGIC")
    # 2. hlen / JSON
    hlen = struct.unpack("<I", raw[8:12])[0]
    if hlen > min(64 * MIB, fsize - 12):
        raise Refuse("ERR_HEADER", "hlen")
    try:
        h = json.loads(raw[12:12 + hlen].decode("utf-8"))
    except Exception:
        raise Refuse("ERR_HEADER", "JSON")
    if not isinstance(h, dict):
        raise Refuse("ERR_HEADER", "header não é objeto")
    pos = 12 + hlen
    if pos + 4 > fsize:
        raise Refuse("ERR_TRUNC", "ilen ausente")
    ilen = struct.unpack("<I", raw[pos:pos + 4])[0]
    if ilen > fsize - pos - 4:
        raise Refuse("ERR_INDEX", "índice não cabe")
    if _isint(h.get("index_len")) and h["index_len"] != ilen:
        raise Refuse("ERR_HEADER", "index_len")
    # 3. schema
    v = h.get("version")
    if not _isint(v, -(1 << 62)):
        raise Refuse("ERR_HEADER", "version")
    if v != 1:
        raise Refuse("ERR_VERSION")
    if h.get("mode") not in ("fidel", "fovea"):
        raise Refuse("ERR_HEADER", "mode")
    if not isinstance(h.get("created_at"), str):
        raise Refuse("ERR_HEADER", "created_at")
    for k in ("file_count", "index_len", "total_usize", "total_csize"):
        if not _isint(h.get(k)):
            raise Refuse("ERR_HEADER", k)
    blocks = h.get("blocks")
    if not isinstance(blocks, list):
        raise Refuse("ERR_HEADER", "blocks")
    if h["file_count"] != len(blocks):
        raise Refuse("ERR_HEADER", "file_count")
    seen = set()
    for b in blocks:
        if not isinstance(b, dict):
            raise Refuse("ERR_HEADER", "bloco")
        if not _isint(b.get("id"), 1):
            raise Refuse("ERR_HEADER", "id")
        p = b.get("path")
        if (not isinstance(p, str) or p == "" or "\0" in p or p.startswith("/")
                or ".." in p.split("/")):
            raise Refuse("ERR_HEADER", "path")
        if p in seen:
            raise Refuse("ERR_DUP", p)
        seen.add(p)
        if not isinstance(b.get("ext"), str):
            raise Refuse("ERR_HEADER", "ext")
        for k in ("off", "csize", "usize"):
            if not _isint(b.get(k)):
                raise Refuse("ERR_HEADER", k)
        if b.get("codec") not in CODECS:
            raise Refuse("ERR_HEADER", "codec")
        if not _isnum(b.get("mtime")) or not _isnum(b.get("proc_ms")):
            raise Refuse("ERR_HEADER", "mtime/proc_ms")
        for k in ("sha256", "sha256_out"):
            if not isinstance(b.get(k), str) or not HEX64.match(b[k]):
                raise Refuse("ERR_HEADER", k)
        if not isinstance(b.get("meta"), dict):
            raise Refuse("ERR_HEADER", "meta")
    idx = raw[pos + 4:pos + 4 + ilen]
    return h, idx, pos + 4 + ilen


def check_mac(h: dict, idx: bytes, passphrase):
    if "mac" not in h:
        if passphrase is not None:
            raise Refuse("ERR_DOWNGRADE")
        return
    if passphrase is None:
        raise Refuse("ERR_NEED_PASSPHRASE")
    k = h.get("kdf")
    if (not isinstance(k, dict) or k.get("algo") != "pbkdf2-sha256"
            or not _isint(k.get("iter")) or not 100_000 <= k["iter"] <= 10_000_000
            or not isinstance(k.get("salt"), str) or len(k["salt"]) > 200):
        raise Refuse("ERR_KDF")
    try:
        salt = base64.b64decode(k["salt"], validate=True)
    except (binascii.Error, ValueError):
        raise Refuse("ERR_KDF", "salt")
    if not 8 <= len(salt) <= 64:
        raise Refuse("ERR_KDF", "salt len")
    if not isinstance(h["mac"], str):
        raise Refuse("ERR_HEADER", "mac")
    try:
        want = base64.b64decode(h["mac"].encode("ascii"), validate=True)
    except (binascii.Error, ValueError, UnicodeError):
        raise Refuse("ERR_MAC", "mac base64")
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, k["iter"])
    canon = json.dumps({a: b for a, b in h.items() if a != "mac"}, sort_keys=True,
                       separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    got = hmac.new(key, canon + b"|" + idx, hashlib.sha256).digest()
    if not hmac.compare_digest(got, want):
        raise Refuse("ERR_MAC")


def check_blocks(h: dict, region: int):
    for b in h["blocks"]:
        if b["off"] + b["csize"] > region:
            raise Refuse("ERR_BLOCK", "fora da região")
        if b["codec"] in ("store", "avif", "jpeg") and b["csize"] > b["usize"]:
            raise Refuse("ERR_BLOCK", "csize > usize")
        if b["codec"] == "zstd" and b["csize"] > b["usize"] + 65536:
            raise Refuse("ERR_BLOCK", "zstd csize")


def open_index(idx: bytes):
    try:
        db = sqlite3.connect(":memory:")
        db.deserialize(idx)
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        db.close()
    except Exception:
        raise Refuse("ERR_INDEX", "sqlite")
    if not TABLES <= names:
        raise Refuse("ERR_INDEX", "tabelas")


def decode_zstd(p: bytes, usize: int) -> bytes:
    out = bytearray()
    pos, fno = 0, 0
    dctx = zstd.ZstdDecompressor()
    while pos < len(p):
        head = p[pos:pos + 4]
        if head != ZMAGIC:
            if fno == 0:
                raise Refuse("ERR_FRAME_MAGIC")
            if len(head) == 4 and 0x184D2A50 <= struct.unpack("<I", head)[0] <= 0x184D2A5F:
                raise Refuse("ERR_FRAME_SKIPPABLE")
            raise Refuse("ERR_FRAME_TRAILING")
        left = len(p) - pos
        try:
            fcs = zstd.frame_content_size(p[pos:pos + 32])
        except Exception:
            fcs = -1
        if fcs >= 0:
            if fno == 0 and fcs > usize:
                raise Refuse("ERR_USIZE")
            if fcs > left * 5000 + MIB:
                raise Refuse("ERR_TETO")
            if len(out) + fcs > usize:
                raise Refuse("ERR_SOMA")
        o = dctx.decompressobj()
        fed = fout = 0
        while not o.eof and pos + fed < len(p):
            piece = p[pos + fed:pos + fed + 512]
            fed += len(piece)
            try:
                r = o.decompress(piece)
            except zstd.ZstdError:
                raise Refuse("ERR_FRAME", "decode")
            fout += len(r)
            out += r
            if fout > fed * 5000 + MIB:
                raise Refuse("ERR_BOMBA")
            if len(out) > usize:
                raise Refuse("ERR_TOTAL", "excede usize")
        if not o.eof:
            raise Refuse("ERR_FRAME_TRUNC")
        used = fed - len(o.unused_data or b"")
        if used <= 0:
            raise Refuse("ERR_FRAME", "consumo 0")
        if fcs >= 0 and fout != fcs:
            raise Refuse("ERR_FRAME_FCS")
        pos += used
        fno += 1
        if fno == 1 and pos == len(p) and fcs >= 0 and fcs != usize:
            raise Refuse("ERR_USIZE")
    if len(out) != usize:
        raise Refuse("ERR_TOTAL")
    return bytes(out)


def find_member(blocks, member: str):
    for pred in (lambda p: p == member, lambda p: p.endswith("/" + member),
                 lambda p: member in p):
        m = [b for b in blocks if pred(b["path"])]
        if m:
            if len(m) > 1:
                raise Refuse("ERR_AMBIGUOUS")
            return m[0]
    raise Refuse("ERR_NOT_FOUND", member)


def extract(raw: bytes, member: str, passphrase=None, max_size=None) -> bytes:
    h, idx, bs = parse_header(raw)                    # 1-4
    check_mac(h, idx, passphrase)                     # 5
    check_blocks(h, len(raw) - bs)                    # 6
    open_index(idx)                                   # 7
    b = find_member(h["blocks"], member)              # 8 (§5)
    limit = DEFAULT_MAX if max_size is None else max_size
    if limit > 0 and b["usize"] > limit:
        raise Refuse("ERR_SIZE")
    payload = raw[bs + b["off"]: bs + b["off"] + b["csize"]]
    out = decode_zstd(payload, b["usize"]) if b["codec"] == "zstd" else payload
    if hashlib.sha256(out).hexdigest() != b["sha256_out"]:
        raise Refuse("ERR_SHA256")
    return out


def main() -> int:
    vet = Path(sys.argv[1] if len(sys.argv) > 1 else "vetores")
    c = json.loads((vet / "contrato.json").read_text())
    ok = bad = 0

    def chk(name, cond, extra=""):
        nonlocal ok, bad
        ok += bool(cond); bad += not cond
        print(f"  [{ok+bad:>2}] {'ok  ' if cond else 'FAIL'} {name} {'' if cond else extra}")

    for v in c["validos"]:
        raw = (vet / v["arquivo"]).read_bytes()
        chk(f"{v['arquivo']}: sha256 do arquivo", hashlib.sha256(raw).hexdigest() == v["sha256"])
        for m in v["membros"]:
            try:
                out = extract(raw, m["path"], v.get("passphrase"))
                chk(f"{v['arquivo']}: {m['path']}", hashlib.sha256(out).hexdigest() == m["sha256_out"])
            except Refuse as e:
                chk(f"{v['arquivo']}: {m['path']}", False, f"recusou {e.codigo}")
    for a in c["ataques"]:
        raw = (vet / a["arquivo"]).read_bytes()
        chk(f"{a['arquivo']}: sha256 do arquivo", hashlib.sha256(raw).hexdigest() == a["sha256"])
        op = a["operacao"]
        pw = op.split("passphrase=")[1].rstrip(")") if "passphrase=" in op else None
        try:
            extract(raw, op.split()[1], pw)
            chk(f"{a['arquivo']}: recusado ({a['codigo']})", False, "aceito!")
        except Refuse as e:
            chk(f"{a['arquivo']}: recusado ({a['codigo']})", e.codigo == a["codigo"], f"veio {e.codigo}")
    print(f"\n== independente: {ok}/{ok+bad} passaram, {bad} falharam ==")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
