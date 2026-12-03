#!/usr/bin/env python3
"""GERA/ATUALIZA os vetores do formato v1.0 (final) — IDEMPOTENTE.

Regra do congelamento: os pacotes VÁLIDOS não são regenerados se já
existem (created_at/mtimes mudariam os hashes). Este script só cria
o que falta e RECONSTRÓI `contrato.json`/`VETORES.md` a partir dos
arquivos presentes. Se o formato mudar, isso é v2 — não é rodar isto.

Uso: python3 vetores/gerar_vetores.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

import zstandard
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from seuformato import container, indexer  # noqa: E402

AQUI = Path(__file__).resolve().parent
ENTRADA = AQUI / "_entrada"
PASSPHRASE = "seuformato-v1"      # documentada — é dado do contrato
MAGIC = b"SEUFMT\x01\x00"

# códigos esperados por arquivo de ataque (contrato v1.0 §7)
CODIGOS_ATAQUE = {
    "v1_ataque_magic.seu": "ERR_MAGIC",
    "v1_ataque_usize.seu": "ERR_USIZE",
    "v1_ataque_loop.seu": "ERR_TOTAL",
    "v1_ataque_mac.seu": "ERR_MAC",
    "v1_ataque_skippable.seu": "ERR_FRAME_SKIPPABLE",
    "v1_ataque_lixo.seu": "ERR_FRAME_TRAILING",
    "v1_ataque_teto.seu": "ERR_TETO",
    "v1_ataque_version.seu": "ERR_VERSION",
    "v1_ataque_soma.seu": "ERR_SOMA",
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def canon_blocks(seu: Path) -> list[dict]:
    raw = seu.read_bytes()
    hlen = struct.unpack("<I", raw[8:12])[0]
    return json.loads(raw[12:12 + hlen].decode())["blocks"]


def mini_index() -> bytes:
    """Índice SQLite mínimo com o schema completo (§4) — todo pacote
    (inclusive os sintéticos) precisa das 5 tabelas."""
    import sqlite3
    import sqlite_vec
    fd, p = tempfile.mkstemp(suffix=".idx")
    os.close(fd)
    db = sqlite3.connect(p)
    sqlite_vec.load(db)
    db.executescript(indexer.SCHEMA)
    db.commit()
    db.close()
    b = Path(p).read_bytes()
    os.unlink(p)
    return b


def completa(b: dict, i: int) -> dict:
    """Preenche o schema completo do contrato v1.0 num bloco sintético."""
    b.setdefault("id", i)
    b.setdefault("ext",
                "." + b["path"].rsplit(".", 1)[-1] if "." in b["path"]
                else "")
    b.setdefault("mtime", 1_700_000_000)
    b.setdefault("sha256_out", b["sha256"])
    b.setdefault("meta", {})
    b.setdefault("proc_ms", 0.0)
    return b


def escrever(header: dict, index: bytes, payloads: list[bytes],
             out: Path) -> None:
    """Monta o pacote com offs recalculados na ordem dos blocos."""
    regiao = bytearray()
    for b, p in zip(header["blocks"], payloads):
        b["off"] = len(regiao)
        b["csize"] = len(p)
        regiao += p
    header["index_len"] = len(index)
    header["total_csize"] = sum(b["csize"] for b in header["blocks"])
    hj = json.dumps(header, ensure_ascii=False).encode()
    out.write_bytes(MAGIC + struct.pack("<I", len(hj)) + hj
                    + struct.pack("<I", len(index)) + index
                    + bytes(regiao))


def ler_pacote(seu: Path) -> tuple[dict, bytes, dict[str, bytes]]:
    """Header, índice e payloads por path (para injeção de payload)."""
    raw = seu.read_bytes()
    hlen = struct.unpack("<I", raw[8:12])[0]
    header = json.loads(raw[12:12 + hlen].decode())
    ilen_off = 12 + hlen
    ilen = struct.unpack("<I", raw[ilen_off:ilen_off + 4])[0]
    index = raw[ilen_off + 4:ilen_off + 4 + ilen]
    bs = ilen_off + 4 + ilen
    payloads = {b["path"]: raw[bs + b["off"]:bs + b["off"] + b["csize"]]
                for b in header["blocks"]}
    return header, index, payloads


def injetar(base: Path, membro: str, novo: bytes, out: Path,
            usize: int | None = None, sha_out: str | None = None) -> None:
    """Substitui o payload de `membro` num pacote existente (sem tocar
    nos demais) — usado pelos vetores de regra do decoder."""
    header, index, payloads = ler_pacote(base)
    payloads[membro] = novo
    for b in header["blocks"]:
        if b["path"] == membro:
            if usize is not None:
                b["usize"] = usize
            if sha_out is not None:
                b["sha256_out"] = sha_out
            b["sha256"] = hashlib.sha256(novo).hexdigest()
    escrever(header, index, [payloads[b["path"]] for b in header["blocks"]],
             out)


def gerar_validos() -> None:
    shutil.rmtree(ENTRADA, ignore_errors=True)
    ENTRADA.mkdir(parents=True)
    (ENTRADA / "texto.txt").write_text(
        "Arquivo de teste do formato .seuformato v1.0 final.\n"
        "Acentuação: ção, é, á, í, ó, ú, ã, õ — caixa ALTa.\n"
        "Linha3 com números: 1234567890 e símbolos !@#$%&*().\n",
        encoding="utf-8")
    (ENTRADA / "dados.csv").write_text(
        "id,nome,valor\n1,alfa,10.5\n2,bêta,20.25\n3,gamma,30.75\n",
        encoding="utf-8")
    linha = ("linha de texto repetitivo para forçar vários frames "
             "zstd de um megabyte cada um\n")
    (ENTRADA / "grande.txt").write_text(linha * 14500, encoding="utf-8")
    (ENTRADA / "vazio.txt").write_text("", encoding="utf-8")
    (ENTRADA / "subpasta").mkdir()
    (ENTRADA / "subpasta" / "nota da ção.txt").write_text(
        "arquivo com acento e espaço no caminho\n", encoding="utf-8")
    im = Image.new("RGB", (320, 240))
    px = im.load()
    for y in range(240):
        for x in range(320):
            px[x, y] = ((x * 255) // 319, (y * 255) // 239,
                        ((x + y) * 255) // 557)
    im.save(ENTRADA / "foto.jpg", format="JPEG", quality=90)

    for modo, nome, pw in (
        ("fidel", "v1_fidel.seu", None),
        ("fovea", "v1_fovea.seu", None),
        ("fidel", "v1_protegido.seu", PASSPHRASE),
        ("fidel", "v1_regra_bordas.seu", None),   # vazio + acento/espaço
    ):
        out = AQUI / nome
        if not out.exists():
            container.pack(ENTRADA, out, mode=modo, passphrase=pw)

    # frame SEM content size (fcs=-1) que DEVE ser aceito — o pack não
    # gera, mas a spec manda aceitar; injetado no fidel (payload novo,
    # offs recalculados, conteúdo final idêntico). O conteúdo vem da
    # EXTRAÇÃO do fidel congelado — nunca da ENTRADA (que pode mudar
    # entre rodadas sem tocar no pacote congelado).
    fcs1 = AQUI / "v1_regra_fcs_menos1.seu"
    if not fcs1.exists():
        tmpx = AQUI / "_extr.tmp"
        conteudo = container.extract(str(AQUI / "v1_fidel.seu"),
                                     "texto.txt", tmpx).read_bytes()
        tmpx.unlink(missing_ok=True)
        fr = zstandard.ZstdCompressor(write_content_size=False) \
            .compress(conteudo)
        injetar(AQUI / "v1_fidel.seu", "texto.txt", fr, fcs1,
                sha_out=hashlib.sha256(conteudo).hexdigest())
    shutil.rmtree(ENTRADA)


def gerar_ataques() -> None:
    fidel = (AQUI / "v1_fidel.seu").read_bytes()
    hlen = struct.unpack("<I", fidel[8:12])[0]

    def dump(blob: bytes, nome: str) -> None:
        (AQUI / nome).write_bytes(blob)

    # 1) magic corrompido
    if not (AQUI / "v1_ataque_magic.seu").exists():
        bad = bytearray(fidel)
        bad[0] ^= 0xFF
        dump(bytes(bad), "v1_ataque_magic.seu")

    # 2) usize do bloco forjado p/1 (fcs > usize)
    if not (AQUI / "v1_ataque_usize.seu").exists():
        raw = bytearray(fidel)
        hd = json.loads(raw[12:12 + hlen].decode())
        for i, b in enumerate(hd["blocks"]):
            if b["path"] == "texto.txt":
                hd["blocks"][i]["usize"] = 1
        h2 = json.dumps(hd).encode()
        dump(bytes(raw[:8]) + struct.pack("<I", len(h2)) + h2
             + bytes(raw[12 + hlen:]), "v1_ataque_usize.seu")

    # 3) loop -1: frame sem content size + usize 1 GiB, schema COMPLETO
    #    (fortalecido no v1.0 final: cai em ERR_TOTAL — o decoder para
    #    em 100 B em vez de expandir até 1 GiB)
    if not (AQUI / "v1_ataque_loop.seu").exists():
        fr = zstandard.ZstdCompressor(write_content_size=False) \
            .compress(b"A" * 100)
        bloco = completa({
            "path": "loop.txt", "codec": "zstd", "csize": len(fr),
            "usize": 1024 * 1024 * 1024,
            "sha256": hashlib.sha256(fr).hexdigest(),
            "sha256_out": hashlib.sha256(b"A" * 100).hexdigest(),
            "off": 0,
        }, 1)
        idx = mini_index()
        header = {
            "version": 1, "mode": "fidel",
            "created_at": "2026-01-01T00:00:00-04:00",
            "file_count": 1, "index_len": len(idx),
            "total_usize": bloco["usize"], "total_csize": len(fr),
            "blocks": [bloco],
        }
        escrever(header, idx, [fr], AQUI / "v1_ataque_loop.seu")

    # 4) MAC adulterado: flipa 1 byte DENTRO da região do índice
    if not (AQUI / "v1_ataque_mac.seu").exists():
        prot = (AQUI / "v1_protegido.seu").read_bytes()
        hlenp = struct.unpack("<I", prot[8:12])[0]
        ilen_off = 12 + hlenp
        ilen = struct.unpack("<I", prot[ilen_off:ilen_off + 4])[0]
        bad = bytearray(prot)
        bad[ilen_off + 4 + ilen // 2] ^= 0xFF
        dump(bytes(bad), "v1_ataque_mac.seu")

    base = AQUI / "v1_fidel.seu"

    # 5) skippable frame NO MEIO (após um frame zstd válido)
    if not (AQUI / "v1_ataque_skippable.seu").exists():
        # payload = frame normal + skippable frame ("skip"); usize do
        # bloco acompanhando o conteúdo novo (senão ERR_USIZE dispara
        # antes do skippable)
        conteudo = b"conteudo normal de teste\n" * 10
        fr = zstandard.ZstdCompressor().compress(conteudo)
        sk = b"\x50\x2a\x4d\x18" + struct.pack("<I", 4) + b"skip"
        injetar(base, "dados.csv", fr + sk, AQUI / "v1_ataque_skippable.seu",
                usize=len(conteudo),
                sha_out=hashlib.sha256(conteudo).hexdigest())

    # 6) lixo após o último frame
    if not (AQUI / "v1_ataque_lixo.seu").exists():
        conteudo = b"conteudo normal de teste\n" * 10
        fr = zstandard.ZstdCompressor().compress(conteudo)
        injetar(base, "dados.csv", fr + b"\x00\x01\x02",
                AQUI / "v1_ataque_lixo.seu",
                usize=len(conteudo),
                sha_out=hashlib.sha256(conteudo).hexdigest())

    # 7) fcs > teto no 2º frame (mesma receita da regressão: 1,6 MiB
    #    declarados com ~100 B de input restante → ERR_TETO)
    if not (AQUI / "v1_ataque_teto.seu").exists():
        f1 = zstandard.ZstdCompressor().compress(b"a" * 1_999_900)
        f2 = zstandard.ZstdCompressor().compress(b"b" * 1_600_000)
        injetar(base, "dados.csv", f1 + f2, AQUI / "v1_ataque_teto.seu",
                usize=2_000_000,
                sha_out=hashlib.sha256(
                    b"conteudo normal de teste\n" * 10).hexdigest())

    # 8) version=2 no header → ERR_VERSION
    if not (AQUI / "v1_ataque_version.seu").exists():
        raw = bytearray(fidel)
        hd = json.loads(raw[12:12 + hlen].decode())
        hd["version"] = 2
        h2 = json.dumps(hd).encode()
        dump(bytes(raw[:8]) + struct.pack("<I", len(h2)) + h2
             + bytes(raw[12 + hlen:]), "v1_ataque_version.seu")

    # 9) frames somariam > usize → ERR_SOMA (dois frames quase
    #    incompressíveis, usize entre o primeiro frame e a soma;
    #    usize ≥ csize-64KiB para o check de bloco não disparar antes)
    if not (AQUI / "v1_ataque_soma.seu").exists():
        f1 = zstandard.ZstdCompressor().compress(os.urandom(300_000))
        f2 = zstandard.ZstdCompressor().compress(os.urandom(300_000))
        injetar(base, "dados.csv", f1 + f2, AQUI / "v1_ataque_soma.seu",
                usize=560_000,
                sha_out=hashlib.sha256(b"soma").hexdigest())


def montar_contrato() -> None:
    contrato: dict = {
        "formato": "seuformato/1.0",
        "gerado_com": "POC Python (leitor de referência)",
        "aviso": "não regenerar os pacotes válidos — mudou = v2; "
                 "contrato.json/VETORES.md são reconstruídos deste script",
        "validos": [],
        "ataques": [],
    }
    for nome in ("v1_fidel.seu", "v1_fovea.seu", "v1_protegido.seu",
                 "v1_regra_bordas.seu", "v1_regra_fcs_menos1.seu"):
        p = AQUI / nome
        if not p.exists():
            continue
        entrada = {
            "arquivo": nome, "sha256": sha256_file(p),
            "modo": json.loads(p.read_bytes()[12:12 + struct.unpack(
                "<I", p.read_bytes()[8:12])[0]].decode())["mode"],
            "membros": [
                {"path": b["path"], "codec": b["codec"],
                 "csize": b["csize"], "usize": b["usize"],
                 "sha256": b["sha256"], "sha256_out": b["sha256_out"]}
                for b in canon_blocks(p)],
        }
        if nome == "v1_protegido.seu":
            entrada["passphrase"] = PASSPHRASE
        contrato["validos"].append(entrada)

    for nome, codigo in CODIGOS_ATAQUE.items():
        p = AQUI / nome
        if not p.exists():
            continue
        pw = PASSPHRASE if nome == "v1_ataque_mac.seu" else None
        oper = "extract texto.txt" + (
            f" (passphrase={pw})" if pw else " (sem passphrase)")
        if nome == "v1_ataque_loop.seu":
            oper = "extract loop.txt (sem passphrase)"
        elif nome in ("v1_ataque_skippable.seu", "v1_ataque_lixo.seu",
                      "v1_ataque_teto.seu", "v1_ataque_soma.seu"):
            oper = "extract dados.csv (sem passphrase)"
        contrato["ataques"].append({
            "arquivo": nome, "sha256": sha256_file(p),
            "operacao": oper, "codigo": codigo})

    (AQUI / "contrato.json").write_text(
        json.dumps(contrato, ensure_ascii=False, indent=2) + "\n")

    # VETORES.md legível
    L = ["# Vetores de teste — formato .seuformato v1.0 final (congelado)\n"]
    L.append("Bytes congelados; **não regenerar** os pacotes. Qualquer "
             "leitor (incl. a porta Rust) deve: abrir os `validos` e "
             "reproduzir os `sha256` das extrações; recusar os "
             "`ataques` com o **código** documentado (§7 da "
             "`FORMATO_V1.md`; mensagens são livres). Fonte da verdade "
             "por máquina: `contrato.json` — verifique com "
             "`verificar_vetores.py`.\n")
    for v in contrato["validos"]:
        pw = f" — passphrase `{v['passphrase']}`" \
            if "passphrase" in v else ""
        L.append(f"## {v['arquivo']} (modo {v['modo']}){pw}")
        L.append(f"* sha256 do arquivo: `{v['sha256']}`")
        L.append("* membros (path — codec — csize/usize — sha256 — "
                 "sha256_out se diferente):")
        for m in v["membros"]:
            extra = ("" if m["sha256_out"] == m["sha256"]
                     else f" — saída `{m['sha256_out']}`")
            L.append(f"  * `{m['path']}` — {m['codec']} — "
                     f"{m['csize']}/{m['usize']} — `{m['sha256']}`{extra}")
        L.append("")
    L.append("## Ataques (devem ser recusados com o CÓDIGO)")
    L.append("")
    L.append("| Arquivo | Operação | Código esperado |")
    L.append("|---|---|---|")
    for a in contrato["ataques"]:
        L.append(f"| {a['arquivo']} | {a['operacao']} | `{a['codigo']}` |")
    L.append("")
    L.append("Códigos sem vetor `.seu` (defesa em profundidade; cobertos "
             "pela regressão do leitor de referência): `ERR_BOMBA` "
             "(guarda de enchimento — inatingível com frames zstd "
             "bem-formados: o ratio máximo ~1000× fica abaixo do "
             "5000× da guarda), `ERR_SOMA`, `ERR_FRAME_FCS`, "
             "`ERR_VERSION`.")
    L.append("")
    (AQUI / "VETORES.md").write_text("\n".join(L))


def main() -> None:
    gerar_validos()
    gerar_ataques()
    montar_contrato()
    n_v = len(list(AQUI.glob("v1_*.seu")))
    print(f"vetores presentes: {n_v} pacotes; contrato reconstruído")


if __name__ == "__main__":
    main()
