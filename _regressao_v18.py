#!/usr/bin/env python3
"""Regressão v1.6: checa as correções da Claude (atômico, teto 8 GiB,
performance) + todas as defesas v1.2–v1.5."""
import os, json, hashlib, shutil, subprocess, sys, resource, sqlite3, re, time, copy, hmac, stat, tempfile
from pathlib import Path
from PIL import Image
import zstandard
from seuformato import container, router, indexer

root = Path("_regressao"); shutil.rmtree(root, ignore_errors=True)
(root / "docs").mkdir(parents=True)
(root / "docs" / "nota.txt").write_text("nota simples\n")
(root / "docs" / "grande.txt").write_text("abc" * 5000)
(root / "fidel.jpg").write_bytes(Path("amostra/fotos/paisagem_itacoatiara.jpg").read_bytes())
Image.open(root / "fidel.jpg").convert("RGB").save(root / "fovea.avif",
                                                   format="AVIF", quality=50)
ok = fail = 0

def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1; print(f"  [{ok+fail:>2}] ok   {name}")
    else:
        fail += 1; print(f"  [{ok+fail:>2}] FAIL {name} {extra}")

_IDX_CACHE: bytes | None = None

def mini_index() -> bytes:
    """Índice SQLite mínimo com o schema completo do formato (§4) —
    contrato v1.0 exige as tabelas presentes em TODO pacote."""
    global _IDX_CACHE
    if _IDX_CACHE is None:
        import sqlite_vec
        fd, p = tempfile.mkstemp(suffix=".idx")
        os.close(fd)
        db = sqlite3.connect(p)
        indexer._load_vec(db)
        db.executescript(indexer.SCHEMA)
        db.commit()
        db.close()
        _IDX_CACHE = Path(p).read_bytes()
        os.unlink(p)
    return _IDX_CACHE

def synth(blocks, payload: bytes) -> bytes:
    """Pacote sintético SEM passphrase, com hlen correto — schema
    COMPLETO do contrato v1.0 (header e blocos são completados aqui)."""
    for i, b in enumerate(blocks, 1):
        b.setdefault("id", i)
        b.setdefault("ext",
                    "." + b["path"].rsplit(".", 1)[-1]
                    if "." in b["path"] else "")
        b.setdefault("mtime", 1_700_000_000)
        b.setdefault("sha256_out", b["sha256"])
        b.setdefault("meta", {})
        b.setdefault("proc_ms", 0.0)
    idx = mini_index()
    h = json.dumps({
        "version": 1, "mode": "fidel",
        "created_at": "2026-01-01T00:00:00-04:00",
        "file_count": len(blocks), "index_len": len(idx),
        "total_usize": sum(b["usize"] for b in blocks),
        "total_csize": sum(b["csize"] for b in blocks),
        "blocks": blocks,
    }, separators=(",", ":")).encode()
    return (b"SEUFMT\x01\x00" + len(h).to_bytes(4, "little") + h
            + len(idx).to_bytes(4, "little") + idx + payload)

def dump(blob, name) -> str:
    p = str(root / name); Path(p).write_bytes(blob); return p

def expect_err(fn, frag):
    try:
        fn(); return False
    except container.ArchiveError as e:
        return frag in str(e)

# ---------------------------------------------------------------- pacotes
arch = str(root / "a.seu"); container.pack(root, arch, mode="fidel")
archp = str(root / "ap.seu"); container.pack(root, archp, mode="fidel",
                                             passphrase="segredo123")
raw = bytearray(Path(arch).read_bytes())
hlen = int.from_bytes(raw[8:12], "little"); hd = json.loads(raw[12:12+hlen])
ilen_off = 12 + hlen; ilen = int.from_bytes(raw[ilen_off:ilen_off+4], "little")
bs = ilen_off + 4 + ilen
grande = next(b for b in hd["blocks"] if b["path"] == "docs/grande.txt")

# 1) loop -1: frame SEM content size + usize forjado de 1 GiB
fr_nc = zstandard.ZstdCompressor(level=5, write_content_size=False) \
    .compress(b"A"*100)
blk = [{"path": "loop.txt", "codec": "zstd", "csize": len(fr_nc),
        "usize": 1024*1024*1024,
        "sha256": hashlib.sha256(fr_nc).hexdigest(),
        "sha256_out": hashlib.sha256(b"A"*100).hexdigest(), "off": 0}]
p1 = dump(synth(blk, fr_nc), "atk1.seu")
t0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
try:
    container.extract(p1, "loop.txt"); check("loop -1 recusado", False)
except container.ArchiveError as e:
    d = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - t0
    check("loop -1 recusado", "!=" in str(e), f"({e})")
    check("loop -1 rápido", d < 50*1024, f"+{d} kB")

# 2) -1 legítimo (frame sem content size, usize honesto)
fr = zstandard.ZstdCompressor(level=10, write_content_size=False) \
    .compress(b"abcdefghij"*480)
blk = [{"path": "legit.txt", "codec": "zstd", "csize": len(fr),
        "usize": 4800, "sha256": hashlib.sha256(fr).hexdigest(),
        "sha256_out": hashlib.sha256(b"abcdefghij"*480).hexdigest(), "off": 0}]
p3 = dump(synth(blk, fr), "legit.seu")
out3 = container.extract(p3, "legit.txt")
check("-1 legítimo aceito", out3.read_bytes() == b"abcdefghij"*480)

# 3) enchimento: frame zstd minúsculo -> saída grande (fed*5000+1MiB < saída)
mb = 1
while True:
    bomb = zstandard.ZstdCompressor(level=19).compress(b"\x00"*(mb << 20))
    if len(bomb)*5000 + (1 << 20) < (mb << 20) or mb >= 64:
        break
    mb += 1
blk = [{"path": "fill.bin", "codec": "zstd", "csize": len(bomb),
        "usize": mb << 20,
        "sha256": hashlib.sha256(bomb).hexdigest(), "off": 0}]
pf = dump(synth(blk, bomb), "fill.seu")
check("enchimento recusado",
      expect_err(lambda: container.extract(pf, "fill.bin"), "teto"))

# 4) mensagens v1.2–v1.5
def forge_block(member: str, **fields) -> bytes:
    """Re-serializa o header com campos alterados (arquivo sem MAC)."""
    hd2 = json.loads(bytes(raw[12:12+hlen]).decode())
    for b in hd2["blocks"]:
        if b["path"] == member:
            b.update(fields)
    h2 = json.dumps(hd2).encode()
    return bytes(raw[:8]) + len(h2).to_bytes(4, "little") + h2 \
        + bytes(raw[ilen_off:])

check("usize < módulo", expect_err(lambda: container.extract(
    dump(forge_block("docs/nota.txt", usize=1), "u.seu"),
    "docs/nota.txt"), "mas usize"))
# frame truncado (fonte esgota no meio do frame)
fr_t = zstandard.ZstdCompressor().compress(os.urandom(64))
sk = fr_t[:16]                              # corta no meio do frame
blk = [{"path": "s.bin", "codec": "zstd", "csize": len(sk), "usize": 4096,
        "sha256": hashlib.sha256(sk).hexdigest(), "off": 0}]
check("frame truncado", expect_err(lambda: container.extract(
    dump(synth(blk, sk), "s.seu"), "s.bin"), "zstd truncado"))
r = bytearray(raw); r[bs+grande["off"]] ^= 0xFF
check("magic corrompido", expect_err(lambda: container.extract(
    dump(bytes(r), "m.seu"), "docs/grande.txt"), "magic"))
raw5 = bytearray(raw); raw5[6] = 2          # byte de versão no magic
check("versão forjada", expect_err(lambda: container.extract(
    dump(bytes(raw5), "v.seu"), "docs/nota.txt"), "válido"))
# fcs > teto no 2º frame (left=100 B → cap 1,57 MiB; fcs=1,6 MiB)
f1 = zstandard.ZstdCompressor().compress(b"a"*1_999_900)
f2 = zstandard.ZstdCompressor().compress(b"b"*1_600_000)
mf = f1 + f2
blk = [{"path": "teto.bin", "codec": "zstd", "csize": len(mf),
        "usize": 2_000_000, "sha256": hashlib.sha256(mf).hexdigest(),
        "off": 0}]
check("fcs > teto (2º frame)", expect_err(lambda: container.extract(
    dump(synth(blk, mf), "teto.seu"), "teto.bin"), "> teto"))
# bomba 2º frame: frame1 honesto + frame2 de 300 MiB em ~20 kB
f1 = zstandard.ZstdCompressor().compress(b"x"*4800)
big = zstandard.ZstdCompressor(level=1).compress(b"\x00"*(300 << 20))
mb2 = f1 + big
blk = [{"path": "b2.bin", "codec": "zstd", "csize": len(mb2),
        "usize": 4800 + (300 << 20),
        "sha256": hashlib.sha256(mb2).hexdigest(), "off": 0}]
check("bomba 2º frame", expect_err(lambda: container.extract(
    dump(synth(blk, mb2), "b2.seu"), "b2.bin"), "> teto"))
# usize curto vs longo honesto (frame sem content size)
fr_s = zstandard.ZstdCompressor(write_content_size=False).compress(b"y"*4800)
blk = [{"path": "c.bin", "codec": "zstd", "csize": len(fr_s), "usize": 100,
        "sha256": hashlib.sha256(fr_s).hexdigest(),
        "sha256_out": hashlib.sha256(b"y"*4800).hexdigest(), "off": 0}]
check("usize curto", expect_err(lambda: container.extract(
    dump(synth(blk, fr_s), "c.seu"), "c.bin"), "> usize"))
blk[0]["usize"] = 4800
blk[0]["sha256_out"] = hashlib.sha256(b"y"*100).hexdigest()
fr_l = zstandard.ZstdCompressor(write_content_size=False).compress(b"y"*100)
blk[0]["csize"] = len(fr_l); blk[0]["sha256"] = hashlib.sha256(fr_l).hexdigest()
check("usize longo", expect_err(lambda: container.extract(
    dump(synth(blk, fr_l), "d.seu"), "c.bin"), "!="))
# multi-frame honesto
fr1 = zstandard.ZstdCompressor(level=3).compress(b"Ola mundo "*300)
fr2 = zstandard.ZstdCompressor(level=3).compress(b"Fim do arquivo "*200)
mm = fr1 + fr2
mm_out = b"Ola mundo "*300 + b"Fim do arquivo "*200
blk = [{"path": "mf.txt", "codec": "zstd", "csize": len(mm), "usize": 6000,
        "sha256": hashlib.sha256(mm).hexdigest(),
        "sha256_out": hashlib.sha256(mm_out).hexdigest(), "off": 0}]
out = container.extract(dump(synth(blk, mm), "mf.seu"), "mf.txt")
check("multi-frame honesto",
      out.read_bytes() == b"Ola mundo "*300 + b"Fim do arquivo "*200)

# 5) KDF/MAC (pacote com passphrase)
rawp = bytearray(Path(archp).read_bytes())
hlenp = int.from_bytes(rawp[8:12], "little")
hdp = json.loads(rawp[12:12+hlenp])
ilenp_off = 12 + hlenp
ilenp = int.from_bytes(rawp[ilenp_off:ilenp_off+4], "little")

def with_mac(**kw) -> str:
    h2 = copy.deepcopy(hdp); h2.update(kw)
    h2.pop("mac", None)
    body = json.dumps(h2, sort_keys=True, separators=(",", ":")).encode()
    rest = bytes(rawp[ilenp_off:ilenp_off+4+ilenp])
    h2["mac"] = hmac.new(hashlib.sha256(b"segredo123").digest(),
                         body + rest, hashlib.sha256).hexdigest()
    body = json.dumps(h2, sort_keys=True, separators=(",", ":")).encode()
    return dump(bytes(rawp[:8]) + len(body).to_bytes(4, "little") + body + rest,
                "mac.seu")

PW = {"passphrase": "segredo123"}
check("kdf sem iters", expect_err(lambda: container.extract(
    with_mac(kdf={"algo": "pbkdf2-sha256", "salt": "0"*32}),
    "docs/nota.txt", **PW), "kdf"))
check("kdf iters baixo", expect_err(lambda: container.extract(
    with_mac(kdf={"algo": "pbkdf2-sha256", "salt": "0"*32, "iter": 5}),
    "docs/nota.txt", **PW), "kdf"))
check("kdf iter errado", expect_err(lambda: container.extract(
    with_mac(kdf={"algo": "pbkdf2-sha256", "salt": "0"*32, "iter": "x"}),
    "docs/nota.txt", **PW), "kdf"))
check("mac errado", expect_err(lambda: container.extract(
    with_mac(mac="00"*32), "docs/nota.txt", **PW), "MAC"))
check("passphrase errada", expect_err(lambda: container.extract(
    archp, "docs/nota.txt", passphrase="errada"), "MAC"))

# 6) repack fidel byte a byte
d2 = root / "rep"; d2.mkdir()
out = container.extract(arch, "fidel.jpg", d2 / "x.jpg")
check("repack fidel byte a byte",
      out.read_bytes() == (root / "fidel.jpg").read_bytes())
shutil.copy(out, d2 / "fidel.jpg"); out.unlink()
a2 = str(root / "a2.seu"); container.pack(d2, a2, mode="fidel")
b2 = Path(a2).read_bytes()
m2 = {b["path"]: b for b in
      json.loads(b2[12:12+int.from_bytes(b2[8:12], "little")])["blocks"]}
blk_fidel = next(b for b in hd["blocks"] if b["path"] == "fidel.jpg")
check("repack csize idêntico", m2["fidel.jpg"]["csize"] == blk_fidel["csize"])
check("repack sha256 idêntico", m2["fidel.jpg"]["sha256"] == blk_fidel["sha256"])

# 7) fovea byte a byte
fovea = str(root / "f.seu"); container.pack(root, fovea, mode="fovea")
fraw = Path(fovea).read_bytes()
hf = json.loads(fraw[12:12+int.from_bytes(fraw[8:12], "little")])
fo = [b for b in hf["blocks"] if b["path"] == "fovea.avif"][0]
out = container.extract(fovea, "fovea.avif", d2 / "f.avif")
check("fovea = sha256_out",
      hashlib.sha256(out.read_bytes()).hexdigest() == fo["sha256_out"])
check("fovea menor", fo["csize"] < blk_fidel["csize"])

# 8) índice / FTS5
d3 = root / "corpus"; d3.mkdir()
(d3 / "a.txt").write_text("cachorro gato casa" * 50)
(d3 / "b.txt").write_text("carro moto estrada" * 50)
(d3 / "c.txt").write_text("cachorro carro viagem" * 50)
a3 = str(root / "i.seu"); container.pack(d3, a3, mode="fidel")
rows = container.search(a3, "cachorro")
check("FTS5", len(rows) >= 2, f"n={len(rows)}")
rows_sem = container.search(a3, "carro viajar", semantic=True)
check("busca semântica", isinstance(rows_sem, list))

# 9) extração streaming byte a byte
for name in ("docs/nota.txt", "docs/grande.txt"):
    o = container.extract(arch, name, root / "out.bin")
    check(f"streaming {name}", o.read_bytes() == (root / name).read_bytes())

# 10) --max-size / off
r = subprocess.run([sys.executable, "-m", "seuformato", "extract", arch,
                    "docs/grande.txt", "-o", str(root/"mm.bin"),
                    "--max-size", "100"], capture_output=True, text=True)
check("--max-size", r.returncode == 1 and "max-size" in (r.stderr + r.stdout))
r = subprocess.run([sys.executable, "-m", "seuformato", "extract", p3,
                    "legit.txt", "-o", str(root/"off.bin"),
                    "--max-size", "off"], capture_output=True, text=True)
check("--max-size off aceita", r.returncode == 0 and Path(root/"off.bin").exists())

# 11) ATOMICIDADE (novidade v1.6)
destino = root / "precioso.txt"; destino.write_text("conteudo precioso\n")
r = subprocess.run([sys.executable, "-m", "seuformato", "extract", arch,
                    "naoexiste.txt", "-o", str(destino)],
                   capture_output=True, text=True)
check("membro inexistente preserva destino",
      destino.read_text() == "conteudo precioso\n" and r.returncode == 1,
      f"rc={r.returncode}")
check("sem .part residual", not (root/"precioso.txt.part").exists())
destino2 = root / "precioso2.bin"; destino2.write_bytes(b"segredo\n")
r = subprocess.run([sys.executable, "-m", "seuformato", "extract", p1,
                    "loop.txt", "-o", str(destino2),
                    "--max-size", "off"], capture_output=True, text=True)
check("falha sha256 preserva destino",
      destino2.read_bytes() == b"segredo\n" and r.returncode == 1,
      f"rc={r.returncode} {r.stderr[-120:]}")
check("sem .part residual (2)", not (root/"precioso2.bin.part").exists())
# decode corrompido preserva
destino3 = root / "precioso3.bin"; destino3.write_bytes(b"binario\n")
raw7 = bytearray(raw); raw7[bs+grande["off"]+3] ^= 0xFF
r = subprocess.run([sys.executable, "-m", "seuformato", "extract",
                    dump(bytes(raw7), "dec.seu"), "docs/grande.txt",
                    "-o", str(destino3)], capture_output=True, text=True)
check("falha decode preserva destino",
      destino3.read_bytes() == b"binario\n" and r.returncode == 1,
      f"rc={r.returncode}")

# 11b) TEMPORÁRIO SEGURO (v1.7): nome aleatório, não segue symlink
victima = root / "vitima.txt"; victima.write_text("segredo da vitima\n")
syu = root / "syu.txt"
lig = root / "syu.txt.part"
lig.unlink(missing_ok=True)
lig.symlink_to("vitima.txt")
o = container.extract(arch, "docs/nota.txt", syu)
check("symlink .part: vítima intacta",
      victima.read_text() == "segredo da vitima\n")
check("symlink .part: extração byte a byte",
      o.read_bytes() == (root / "docs/nota.txt").read_bytes())
lig.unlink(missing_ok=True)
meupart = root / "meu.part"; meupart.write_text("nao me toque\n")
o = container.extract(arch, "docs/nota.txt", root / "meu")
check(".part pré-existente preservado",
      meupart.read_text() == "nao me toque\n"
      and o.read_bytes() == (root / "docs/nota.txt").read_bytes())
check("sem temporário oculto residual",
      not list(root.glob(".*.part")))

# 11c) PERMISSÕES E DESTINOS ESPECIAIS (v1.8)
sec = root / "secreto.txt"; sec.write_text("x\n")
os.chmod(sec, 0o600)
container.extract(arch, "docs/nota.txt", sec)
check("0600 preservado ao sobrescrever",
      stat.S_IMODE(sec.stat().st_mode) == 0o600
      and sec.read_bytes() == (root / "docs/nota.txt").read_bytes())
sec.unlink()
alvo = root / "alvo.txt"; alvo.write_text("ALVO ORIGINAL\n")
lig2 = root / "lig.txt"; lig2.symlink_to("alvo.txt")
container.extract(arch, "docs/nota.txt", lig2)
check("destino symlink substituído, alvo intacto",
      not lig2.is_symlink()
      and alvo.read_text() == "ALVO ORIGINAL\n")
lig2.unlink(); alvo.unlink()
ddir = root / "dirdest"; ddir.mkdir()
try:
    container.extract(arch, "docs/nota.txt", ddir)
    check("diretório como destino recusado", False)
except container.ArchiveError as e:
    check("diretório como destino recusado", "diretório" in str(e))
ddir.rmdir()

# 12) teto padrão 8 GiB (usize forjado gigante, sem --max-size)
p8 = dump(forge_block("docs/grande.txt", usize=9663676416), "huge.seu")
t0 = time.perf_counter()
r = subprocess.run([sys.executable, "-m", "seuformato", "extract", p8,
                    "docs/grande.txt", "-o", str(root/"nao_deve.bin")],
                   capture_output=True, text=True)
dt = time.perf_counter() - t0
check("teto padrão 8 GiB", r.returncode == 1 and "max-size" in
      (r.stderr + r.stdout) and dt < 2, f"rc={r.returncode} {dt:.2f}s")
check("não gravou o arquivo gigante", not (root/"nao_deve.bin").exists())

# 13) OCR + embeddings (extensão §4.2 — v1.14)
from seuformato import embed as embed_mod
from seuformato.ocr import available as ocr_ok

# meta.embed_model gravado no pack novo (MiniLM se disponível, senão v1)
st13 = container.open_archive(a3)
em = st13[2].execute("SELECT v FROM meta WHERE k='embed_model'").fetchone()
check("meta.embed_model presente",
      em is not None and em[0] in (embed_mod.MINILM_MODEL, embed_mod.HASH_MODEL),
      str(em))

# OCR: a foto da nota entra no FTS5 (pulado se tesseract ausente)
if ocr_ok():
    d13 = root / "ocr"; d13.mkdir(exist_ok=True)
    (d13 / "nota.jpg").write_bytes(
        Path("amostra/fotos/IMG_8492_nota_fiscal.jpg").read_bytes())
    a13 = str(root / "ocr.seu"); container.pack(d13, a13, mode="fidel")
    rows13 = container.search(a13, "serviço")
    check("OCR no FTS5", any("nota" in r["path"] for r in rows13),
          f"n={len(rows13)}")
    st13b = container.open_archive(a13)
    tx = st13b[2].execute("SELECT text FROM files WHERE ext='.jpg'").fetchone()
    check("texto OCR indexado", tx is not None and len(tx[0]) > 50,
          f"len={tx and len(tx[0])}")
else:
    print("  [i]    tesseract ausente — checks de OCR pulados")

# vetores congelados (pré-v1.14) NÃO têm a chave => busca em hashing
stv = container.open_archive("vetores/v1_fidel.seu")
rowv = stv[2].execute("SELECT v FROM meta WHERE k='embed_model'").fetchone()
check("vetores congelados sem embed_model (v1)", rowv is None, str(rowv))
try:
    rows_v = container.search("vetores/v1_fidel.seu", "foto", semantic=True)
    check("índice v1 busca semântica em hashing", isinstance(rows_v, list))
except Exception as e:
    check("índice v1 busca semântica em hashing", False, str(e))

# backends: assinatura384-d L2 em ambos; v1 explícito funciona offline
if embed_mod.minilm_available():
    vm = embed_mod.embed("nota fiscal", model=embed_mod.MINILM_MODEL)
    nm = sum(x * x for x in vm) ** 0.5
    check("MiniLM384-d L2-normalizado",
          len(vm) == 384 and abs(nm - 1) < 1e-4, f"dim={len(vm)} |n|={nm:.4f}")
else:
    print("  [i]    fastembed ausente — MiniLM pulado (fallback = v1)")
vh = embed_mod.embed("nota fiscal", model=embed_mod.HASH_MODEL)
check("backend v1 explícito384-d", len(vh) == 384, f"dim={len(vh)}")

# v1.16: modo auto SEM cache => hash IMEDIATO (nunca trava ~40 s
# baixando — fastembed retenta3× quando o HF está inacessível)
_estado = (embed_mod._minilm, embed_mod._minilm_tried, embed_mod._model_cached)
embed_mod._minilm, embed_mod._minilm_tried = None, False
embed_mod._model_cached = lambda: False
t0 = time.perf_counter()
m_auto = embed_mod.current_model()
dt_auto = time.perf_counter() - t0
(embed_mod._minilm, embed_mod._minilm_tried,
 embed_mod._model_cached) = _estado
check("auto sem cache => hash imediato",
      m_auto == embed_mod.HASH_MODEL and dt_auto < 0.5,
      f"{m_auto} em {dt_auto:.3f}s")

# pack --embed hash grava o id v1 no índice
a16 = str(root / "e16.seu")
container.pack(d3, a16, mode="fidel", embed="hash")
st16 = container.open_archive(a16)
m16 = st16[2].execute("SELECT v FROM meta WHERE k='embed_model'").fetchone()
check("--embed hash grava blake2b-unigram-v1",
      m16 is not None and m16[0] == embed_mod.HASH_MODEL, str(m16))

# ERR_EMBED: índice pede minilm e a leitura não tem (nunca baixa)
if embed_mod.minilm_available():
    a16b = str(root / "e16b.seu")
    container.pack(d3, a16b, mode="fidel", embed="minilm")
    _estado = (embed_mod._minilm, embed_mod._minilm_tried,
               embed_mod._model_cached)
    embed_mod._minilm, embed_mod._minilm_tried = None, False
    embed_mod._model_cached = lambda: False
    try:
        container.search(a16b, "carro", semantic=True)
        check("ERR_EMBED no backend ausente", False, "não recusou")
    except container.ArchiveError as e:
        check("ERR_EMBED no backend ausente", e.codigo == "ERR_EMBED",
              str(e.codigo))
    finally:
        (embed_mod._minilm, embed_mod._minilm_tried,
         embed_mod._model_cached) = _estado
else:
    print("  [i]    MiniLM indisponível — check ERR_EMBED pulado")

# v1.17: variante uniforme (--target-ssim) + peek do backend
import io as _io
import numpy as _np
from skimage.metrics import structural_similarity as _ssim_fn

d17 = root / "u17"; d17.mkdir(exist_ok=True)
(d17 / "foto.jpg").write_bytes(
    Path("amostra/fotos/paisagem_itacoatiara.jpg").read_bytes())
a17 = str(root / "u17.seu")
container.pack(d17, a17, mode="fovea", target_ssim=0.95)
pk17 = container.peek(a17)
check("uniform: campo extra no header",
      pk17.get("fovea") == {"policy": "uniform", "target_ssim": 0.95,
                            "ssim_scale": "full"},
      str(pk17.get("fovea")))
check("peek mostra embed_model",
      pk17.get("embed_model") in
      (embed_mod.MINILM_MODEL, embed_mod.HASH_MODEL),
      str(pk17.get("embed_model")))
extr17 = container.extract(a17, "foto.jpg", root / "u17_out.jpg")
_orig17 = Path("amostra/fotos/paisagem_itacoatiara.jpg").read_bytes()
# v1.19: default = escala full (ladrilhada) — o alvo vale o que se
# vê em tamanho cheio; meta.ssim_scale registra a escala usada
_s17 = _ssim_fn(
    _np.asarray(Image.open(_io.BytesIO(_orig17)).convert("L")),
    _np.asarray(Image.open(root / "u17_out.jpg").convert("L")))
st17b = container.open_archive(a17)
_m17 = st17b[2].execute(
    "SELECT meta FROM files WHERE ext='.jpg'").fetchone()[0]
check("uniform full: SSIM cheio >= alvo", _s17 >= 0.95 - 0.005,
      f"{_s17:.4f}")
check("uniform full: meta.ssim_scale='full'",
      json.loads(_m17).get("ssim_scale") == "full", _m17[:80])
# escala '1024' (tamanho de tela): reduzido >= alvo + escala gravada
a17t = str(root / "u17t.seu")
container.pack(d17, a17t, mode="fovea", target_ssim=0.95,
               ssim_scale="1024")
st17t = container.open_archive(a17t)
_mt = st17t[2].execute(
    "SELECT meta FROM files WHERE ext='.jpg'").fetchone()[0]
check("uniform 1024: meta.ssim_scale='1024'",
      json.loads(_mt).get("ssim_scale") == "1024", _mt[:80])
container.extract(a17t, "foto.jpg", root / "u17t_out.jpg")
_st = _ssim_fn(
    router._luma_small(Image.open(_io.BytesIO(_orig17))),
    router._luma_small(Image.open(root / "u17t_out.jpg")))
check("uniform 1024: SSIM reduzido >= alvo", _st >= 0.95 - 0.005,
      f"{_st:.4f}")
try:
    container.pack(d17, str(root / "u17bad.seu"), mode="fidel",
                   target_ssim=0.95)
    check("target_ssim exige fovea", False, "não recusou")
except container.ArchiveError:
    check("target_ssim exige fovea", True)

# v1.18: falha sem scikit-image = erro claro (nunca store silencioso)
import builtins as _bi
_salvos = {k: sys.modules.pop(k) for k in list(sys.modules)
           if k.startswith("skimage")}
_orig_imp = _bi.__import__
def _blk_imp(name, *a, **k):
    if name.startswith("skimage"):
        raise ImportError("bloqueado p/ teste")
    return _orig_imp(name, *a, **k)
_bi.__import__ = _blk_imp
try:
    container.pack(d17, str(root / "u18bad.seu"), mode="fovea",
                   target_ssim=0.96)
    check("sem scikit-image => ArchiveError", False, "guardou mesmo assim")
except container.ArchiveError as e:
    check("sem scikit-image => ArchiveError", "scikit-image" in str(e),
          str(e))
finally:
    _bi.__import__ = _orig_imp
    sys.modules.update(_salvos)

# v1.18: foto12 MP em subprocesso isolado — busca reduzida (≤1024)
# cortou1,7 GB/34 s p/ ~517 MB/8,5 s; limite folgado p/ pegar regressão
_code12 = r'''
import sys, time, resource, tempfile
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0, ".")
from seuformato import container
rng = np.random.default_rng(7)
w, h = 4000, 3000
x = np.linspace(0, 255, w, dtype=np.uint8)
y = np.linspace(0, 255, h, dtype=np.uint8)
g = np.add.outer(y, x).astype(np.uint16) % 256
img = np.stack([g, np.roll(g, 40, 0), np.roll(g, 80, 1)], axis=2)
img = np.clip(img.astype(np.int16)
              + rng.integers(-12, 13, img.shape, dtype=np.int16),
              0, 255).astype(np.uint8)
with tempfile.TemporaryDirectory() as td:
    d = Path(td) / "in"; d.mkdir()
    Image.fromarray(img).save(d / "grande.jpg", quality=90)
    t0 = time.time()
    r = container.pack(d, Path(td) / "g.seu", mode="fovea",
                       target_ssim=0.96)
    print("dt=%.1f rss_mb=%.0f erros=%d" % (
        time.time() - t0,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        r["uniform_errors"]))
'''
_r12 = subprocess.run([sys.executable, "-c", _code12],
                      capture_output=True, text=True, timeout=300)
if _r12.returncode != 0:
    check("12MP: subprocesso sobrevive", False, _r12.stderr[-200:])
else:
    _dt12 = float(_r12.stdout.split("dt=")[1].split()[0])
    _rss12 = float(_r12.stdout.split("rss_mb=")[1].split()[0])
    check("12MP: RSS < 700 MB e tempo < 60 s",
          _rss12 < 700 and _dt12 < 60, f"rss={_rss12:.0f}MB dt={_dt12:.1f}s")

print(f"\n== {ok}/{ok+fail} passaram, {fail} falharam ==")
sys.exit(1 if fail else 0)
