"""Gera uma pasta de amostra realista e roda a demonstração completa
do .seuformato: pack (fidel vs fovea), peek, busca, grafo e extração.

Uso:  python3 -m seuformato.demo [dir_de_saída]
"""
from __future__ import annotations

import json
import math
import os
import struct
import sys
import time
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _font(size=26):
    for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(cand, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def make_sample(root: Path) -> Path:
    sample = root / "amostra"
    # amostra ESTÁTICA do zip (números do README): não regenerar —
    # fotos recriadas em outra máquina saem com tamanhos diferentes
    # (fonte/PIL) e as medições deixam de reproduzir o documentado
    estaticos = [
        "audio/recibo_voz.wav", "codigo/bloco_zstd.rs",
        "dados/vendas_novembro.csv", "documentos/contrato_aluguel.txt",
        "documentos/recibo_pagamento.txt",
        "fotos/IMG_8492_nota_fiscal.jpg", "fotos/IMG_8493_nota_2.jpg",
        "fotos/paisagem_itacoatiara.jpg",
    ]
    if all((sample / rel).is_file() for rel in estaticos):
        return sample
    (sample / "documentos").mkdir(parents=True, exist_ok=True)
    (sample / "fotos").mkdir(parents=True, exist_ok=True)
    (sample / "codigo").mkdir(parents=True, exist_ok=True)
    (sample / "dados").mkdir(parents=True, exist_ok=True)
    (sample / "audio").mkdir(parents=True, exist_ok=True)

    # --- textos com CPF compartilhado e assunto de pagamento ---
    (sample / "documentos" / "contrato_aluguel.txt").write_text(
        "CONTRATO DE LOCAÇÃO DE IMÓVEL\n"
        "Locador: João da Silva — CPF 123.456.789-00\n"
        "Imóvel: Av. Torquato Tapajós, 1200, Itacoatiara/AM\n"
        "Vigência: 2026-11-28 a 2027-11-28\n"
        "Valor mensal: R$ 1.450,00 — pagamento até o dia 10.\n", encoding="utf-8")

    (sample / "documentos" / "recibo_pagamento.txt").write_text(
        "RECIBO DE PAGAMENTO\n"
        "Recebemos de João da Silva — CPF 123.456.789-00\n"
        "o valor de R$ 1.450,00 referente ao aluguel de novembro/2026.\n"
        "Pagamento do comprovante: veículo placa ABC-1D23, combustível.\n"
        "Itacoatiara/AM, 28 de novembro de 2026.\n", encoding="utf-8")

    # --- foto de documento escaneado (gerada) ---
    doc = Image.new("RGB", (1240, 1754), (248, 248, 245))
    d = ImageDraw.Draw(doc)
    f = _font(30)
    lines = [
        "NOTA FISCAL DE SERVIÇO Nº 4521",
        "Prestador: Amazonas Tech LTDA — CNPJ 12.345.678/0001-90",
        "Tomador: João da Silva — CPF 123.456.789-00",
        "Descrição: manutenção de servidores — R$ 3.200,00",
        "Data: 28/11/2026    Itacoatiara/AM",
        "Assinatura: ______________________________",
    ]
    y = 220
    for ln in lines:
        d.text((140, y), ln, fill=(20, 20, 20), font=f)
        y += 90
    d.rectangle([80, 150, 1160, 1620], outline=(30, 30, 30), width=3)
    # "gramatura de mesa" — leve sujeira/fundo
    for i in range(0, 1240, 60):
        d.line([(i, 1700), (i + 30, 1740)], fill=(220, 218, 212), width=8)
    doc.save(sample / "fotos" / "IMG_8492_nota_fiscal.jpg", quality=95)

    # --- paisagem com ruído de sensor (alvo do modo fóvea) ---
    w, h = 1600, 1200
    sky = Image.new("RGB", (w, h))
    sp = sky.load()
    for yy in range(h):
        t = yy / h
        sp_row = (int(40 + 60 * t), int(90 + 110 * t), int(150 + 60 * t))
        for xx in range(w):
            sp[xx, yy] = sp_row
    noise = Image.effect_noise((w, h), 22).convert("L")
    sky = Image.blend(sky, Image.merge("RGB", (noise, noise, noise)), 0.10)
    d = ImageDraw.Draw(sky)
    d.polygon([(0, 900), (420, 640), (830, 880), (1180, 700), (1600, 940),
               (1600, 1200), (0, 1200)], fill=(38, 74, 46))
    d.ellipse([1250, 120, 1390, 260], fill=(250, 236, 170))
    # zonas de "detalhe" (textura/folhagem) que o roteador deve preservar
    for i in range(260):
        x = (i * 137) % w
        y0 = 880 + ((i * 61) % 260)
        d.line([(x, y0), (x + 9, y0 - 14)], fill=(70, 120, 70), width=2)

    exif = Image.Exif()
    exif[271] = "Canon"
    exif[306] = "2026:11:28 09:15:00"
    exif[34853] = {1: "S", 2: (3, 1), 3: "W", 4: (60, 1)}  # -3.0, -60.0
    sky.save(sample / "fotos" / "paisagem_itacoatiara.jpg",
             quality=96, exif=exif, format="JPEG")

    # nota fiscal também com o mesmo GPS/data
    exif2 = Image.Exif()
    exif2[306] = "2026:11:28 11:40:00"
    exif2[34853] = {1: "S", 2: (3, 1), 3: "W", 4: (60, 1)}
    doc.save(sample / "fotos" / "IMG_8493_nota_2.jpg", quality=94, exif=exif2)

    # --- código e CSV ---
    (sample / "codigo" / "bloco_zstd.rs").write_text(
        "//! Roteador de Atenção — POC em Rust (produção)\n"
        "pub fn route(data: &[u8], kind: Kind) -> Bloco {\n"
        "    match kind {\n"
        "        Kind::Imagem => fovea::compressao_seletiva(data),\n"
        "        Kind::Texto => Bloco::zstd(data, 3),\n"
        "        Kind::Av => Bloco::store(data), // Silero VAD entra aqui\n"
        "    }\n"
        "}\n", encoding="utf-8")

    rows = ["data,descricao,valor"]
    for i in range(1, 41):
        rows.append(f"2026-11-{(i % 28) + 1:02d},venda_{i:03d},{i * 13.7:.2f}")
    (sample / "dados" / "vendas_novembro.csv").write_text(
        "\n".join(rows) + "\n", encoding="utf-8")

    # --- wav: tom + silêncio (alvo do VAD em produção) ---
    with wave.open(str(sample / "audio" / "recibo_voz.wav"), "wb") as wv:
        wv.setnchannels(1)
        wv.setsampwidth(2)
        wv.setframerate(8000)
        frames = bytearray()
        for i in range(8000 * 2):
            v = int(9000 * math.sin(2 * math.pi * 220 * i / 8000)) if i < 8000 else 0
            frames += struct.pack("<h", v)
        wv.writeframes(bytes(frames))

    return sample


def _human(n):
    x = float(n)
    for u in ("B", "KB", "MB"):
        if x < 1024 or u == "MB":
            return f"{x:.1f} {u}"
        x /= 1024
    return f"{n} B"


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    print("== 1) gerando pasta de amostra ==")
    sample = make_sample(root)
    n_files = sum(1 for p in sample.rglob("*") if p.is_file())
    print(f"   {sample}  ({n_files} arquivos)\n")

    from . import container, router

    print("== 2) pack Modo FIEL (sem perdas) ==")
    r1 = container.pack(sample, root / "amostra_fidel.seu", mode="fidel")
    print(f"   {_human(r1['input_bytes'])} → {_human(r1['archive_bytes'])} "
          f"(índice {r1['index_bytes']} B)\n")

    print("== 3) pack Modo FÓVEA (compressão seletiva) ==")
    t0 = time.perf_counter()
    r2 = container.pack(sample, root / "amostra_fovea.seu", mode="fovea")
    dt = (time.perf_counter() - t0) * 1000
    print(f"   {_human(r2['input_bytes'])} → {_human(r2['archive_bytes'])} "
          f"(índice {r2['index_bytes']} B) em {dt:.0f} ms")
    print(f"   economia vs. entrada: {r2['payload_bytes'] / r2['input_bytes']:.1%} "
          f"do original nos blocos\n")

    arc = root / "amostra_fovea.seu"
    print("== 4) PEEK — inspeção SEM descompactar (só header + índice) ==")
    p = container.peek(arc)
    print(f"   modo={p['mode']} arquivos={p['files']} "
          f"índice={_human(p['index_bytes'])}")
    for d, n, sz in p["timeline"]:
        print(f"   {d}: {n} arquivos, {_human(sz)}")
    for k, n in p["edges"]:
        print(f"   arestas {k}: {n}")
    print()

    print("== 5) BUSCA por palavra-chave (FTS5) ==")
    for q in ("comprovante pagamento", "cpf locação"):
        print(f"   q={q!r}")
        for r in container.search(arc, q):
            print(f"      {r['path']}  ({r['codec']})")
    print()

    print("== 6) BUSCA SEMÂNTICA (sqlite-vec kNN) ==")
    for r in container.search(arc, "comprovante de pagamento do carro", semantic=True):
        print(f"   {r['path']}  dist={r['distance']}")
    print()

    print("== 7) GRAFO — conexões automáticas ==")
    for kind, x, y in container.graph(arc):
        print(f"   [{kind.split(':')[0]}] {x} ↔ {y}")
    print()

    print("== 8) EXTRAÇÃO CIRÚRGICA (1 bloco só) ==")
    out = container.extract(arc, "documentos/recibo_pagamento.txt",
                            root / "extraido" / "recibo.txt")
    print(f"   {out}  ({_human(out.stat().st_size)}) — sha256 OK")

    print("\n== 9) AUDITORIA — extract sem -o, MAC e symlinks ==")
    out2 = container.extract(arc, "nota_2")   # busca por substring
    print(f"   extract sem -o + substring 'nota_2' → {out2.name} OK")

    prot = root / "amostra_protegida.seu"
    container.pack(sample, prot, mode="fidel", passphrase="segredo123")
    try:
        container.peek(prot)
        print("   FALHA: peek sem passphrase deveria ser bloqueado")
    except container.ArchiveError as e:
        print(f"   sem passphrase → {e}")
    ok = container.peek(prot, passphrase="segredo123")
    print(f"   com passphrase → OK (MAC ativo={ok['protected']})")

    # flippa 1 byte DENTRO do índice (região autenticada pelo MAC)
    raw = bytearray(prot.read_bytes())
    hlen = int.from_bytes(raw[8:12], "little")
    raw[12 + hlen + 4 + 50] ^= 0xFF
    prot.write_bytes(bytes(raw))
    try:
        container.peek(prot, passphrase="segredo123")
        print("   FALHA: MAC não detectou adulteração do índice")
    except container.ArchiveError as e:
        print(f"   índice adulterado → {e}")

    lnk = root / "_link_teste"
    lnk.mkdir(exist_ok=True)
    try:
        tgt = lnk / "link.txt"
        if tgt.is_symlink() or tgt.exists():
            tgt.unlink()
        os.symlink("/etc/hostname", tgt)
        try:
            container.pack(lnk, root / "_link_teste.seu", mode="fidel")
            print("   FALHA: symlink foi embutido no pacote")
        except container.ArchiveError as e:
            print(f"   symlink ignorado → {e}")
    except OSError as e:
        print(f"   (symlink indisponível: {e})")

    print("\n== 10) AUDITORIA v1.2/v1.3 — bomba, downgrade e DoS pelo KDF ==")
    import zstandard as _z
    bomb_big = b"\x00" * 50_000_000
    bomb = _z.ZstdCompressor(level=19).compress(bomb_big)
    print(f"   bomba: payload {len(bomb)} B, frame declara "
          f"{_z.frame_content_size(bomb)} B, teto = "
          f"{len(bomb) * 5000 + (1 << 20)} B")
    for label, us in (("usize honesto (50 MB)", len(bomb_big)),
                      ("usize forjado baixo (100 B)", 100)):
        try:
            router.decompress(bomb, "zstd", usize=us)
            print(f"   FALHA: {label} passou")
        except ValueError as e:
            print(f"   {label} → recusado ANTES de alocar ({e})")

    prot2 = root / "protegido_v12.seu"
    container.pack(sample, prot2, mode="fidel", passphrase="segredo123")
    raw = bytearray(prot2.read_bytes())
    hlen = int.from_bytes(raw[8:12], "little")
    header = json.loads(raw[12:12 + hlen])
    header.pop("mac", None)
    header.pop("kdf", None)
    new_json = json.dumps(header, ensure_ascii=False).encode()
    prot2.write_bytes(raw[:8] + struct.pack("<I", len(new_json))
                      + new_json + raw[12 + hlen:])
    try:
        container.peek(prot2, passphrase="segredo123")
        print("   FALHA: downgrade (mac removido) aceito com passphrase")
    except container.ArchiveError as e:
        print(f"   downgrade com passphrase → {e}")
    p10 = container.peek(prot2)
    print(f"   sem passphrase → abre como plain (protegido={p10['protected']})"
          " — CLI avisa no stderr")

    # achado v1.3 — DoS pelo kdf.iter: validado ANTES do pbkdf2
    prot3 = root / "kdf_teste.seu"
    container.pack(sample, prot3, mode="fidel", passphrase="segredo123")
    raw = bytearray(prot3.read_bytes())
    hlen = int.from_bytes(raw[8:12], "little")
    base = json.loads(raw[12:12 + hlen])
    for bad_iter in (10 ** 10, 10 ** 9, 1, 10 ** 8):
        base["kdf"]["iter"] = bad_iter
        nj = json.dumps(base, ensure_ascii=False).encode()
        prot3.write_bytes(raw[:8] + struct.pack("<I", len(nj)) + nj
                          + raw[12 + hlen:])
        t0 = time.perf_counter()
        try:
            container.peek(prot3, passphrase="segredo123")
            print(f"   FALHA: kdf.iter={bad_iter} passou")
        except container.ArchiveError as e:
            dt = (time.perf_counter() - t0) * 1000
            print(f"   kdf.iter={bad_iter} → recusado em {dt:.1f} ms: {e}")
    base["kdf"]["iter"] = 200_000
    base["kdf"]["salt"] = "A" * 108        # decodifica p/ 81 B (> 64)
    nj = json.dumps(base, ensure_ascii=False).encode()
    prot3.write_bytes(raw[:8] + struct.pack("<I", len(nj)) + nj
                      + raw[12 + hlen:])
    try:
        container.peek(prot3, passphrase="segredo123")
        print("   FALHA: salt de 81 B passou")
    except container.ArchiveError as e:
        print(f"   kdf.salt de 81 B → {e}")

    print("\n== 11) CONSISTÊNCIA pack→extract (bloqueio v1.4) ==")
    grande = root / "_grande"
    grande.mkdir(exist_ok=True)
    (grande / "zeros.bin").write_bytes(b"\x00" * (10 << 20))   # 10 MiB
    line = b"2026-11-28 12:00:01 ERROR timeout na sessao, retry=3\n"
    (grande / "rep.log").write_bytes(line * (8_800_000 // len(line)))
    (grande / "vazio.txt").write_bytes(b"")
    (grande / "rand.bin").write_bytes(os.urandom(100_000))
    (grande / "ok.txt").write_bytes(b"arquivo de controle\n")

    gseu = root / "_grande.seu"
    rg = container.pack(grande, gseu, mode="fidel")
    print(f"   pack fidel: {rg['input_bytes'] / (1 << 20):.1f} MiB → "
          f"{rg['archive_bytes'] / (1 << 20):.1f} MiB "
          f"(índice {rg['index_bytes'] / (1 << 20):.1f} MiB — teto de "
          "32 KiB de texto/arquivo)")
    for name in ("zeros.bin", "rep.log", "vazio.txt", "rand.bin", "ok.txt"):
        outp = container.extract(gseu, name, root / "_extraido" / name)
        same = outp.read_bytes() == (grande / name).read_bytes()
        print(f"   {name:<12} {outp.stat().st_size:>10} B  "
              f"{'byte a byte OK' if same else 'DIVERGIU!'}")

    print("\n== 12) AUDITORIA v1.5 — loop -1, enchimento e max-size ==")
    import zstandard as _z

    # a) ramo -1: 49 B → 1 MiB com usize forjado de 1 GiB (era loop+RAM)
    f_neg = _z.ZstdCompressor(level=3, write_content_size=False).compress(
        b"\x00" * (1 << 20))
    t0 = time.perf_counter()
    try:
        router.decompress(f_neg, "zstd", usize=1 << 30)
        print("   FALHA: -1 com usize forjado passou")
    except ValueError as e:
        print(f"   -1 usize=1 GiB ({len(f_neg)} B) → recusado em "
              f"{(time.perf_counter() - t0) * 1000:.1f} ms: {e}")

    # b) frame -1 legítimo com usize exato continua extraindo (v1.3)
    data_leg = b"hello world " * 400
    f_leg = _z.ZstdCompressor(level=3,
                              write_content_size=False).compress(data_leg)
    got = router.decompress(f_leg, "zstd", usize=len(data_leg))
    print(f"   -1 legítimo ({len(f_leg)} B → {len(got)} B): "
          f"{'byte a byte OK' if got == data_leg else 'FALHOU'}")

    # c) enchimento: bomba declarada + 1 MiB de frame incompressível
    big300 = b"\x00" * 300_000_000
    bomb300 = _z.ZstdCompressor(level=19).compress(big300)
    del big300
    filler_frame = _z.ZstdCompressor().compress(os.urandom(1 << 20))
    try:
        router.decompress(bomb300 + filler_frame, "zstd",
                          usize=300_000_000 + (1 << 20))
        print("   FALHA: bomba com enchimento passou")
    except ValueError as e:
        print(f"   bomba+enchimento ({len(bomb300)} B + "
              f"{len(filler_frame)} B) → {e}")

    # d) --max-size recusa antes de escrever
    try:
        container.extract(gseu, "zeros.bin", max_size=1000)
        print("   FALHA: max-size não recusou")
    except container.ArchiveError as e:
        print(f"   --max-size 1000 em zeros.bin (10 MiB) → {e}")

    print("\n== 13) ATOMICIDADE — falha NÃO apaga arquivo pré-existente ==")
    # caminho sha256 (store adulterado no pacote fidel)
    destino = root / "precioso.txt"
    destino.write_text("conteúdo precioso do usuário\n")
    raw = bytearray((root / "amostra_fidel.seu").read_bytes())
    hlen = int.from_bytes(raw[8:12], "little")
    ilen_off = 12 + hlen
    ilen = int.from_bytes(raw[ilen_off:ilen_off + 4], "little")
    bs = ilen_off + 4 + ilen
    hd = json.loads(raw[12:12 + hlen])
    blk = next(x for x in hd["blocks"]
               if x["codec"] in ("store", "avif"))
    raw[bs + blk["off"] + blk["csize"] // 2] ^= 0xFF   # adultera o payload
    tampered = root / "_adulterado.seu"
    tampered.write_bytes(bytes(raw))
    try:
        container.extract(tampered, blk["path"], destino)
        print("   FALHA: extração adulterada passou")
    except container.ArchiveError as e:
        intacto = destino.read_text() == "conteúdo precioso do usuário\n"
        sem_part = not (root / "precioso.txt.part").exists()
        print(f"   sha256 falhou ({str(e)[:32]}…) → destino "
              f"{'intacto ✓' if intacto else 'APAGADO ✗'}, .part "
              f"{'limpo ✓' if sem_part else 'residual ✗'}")
    # caminho de decode (zstd corrompido)
    destino2 = root / "precioso2.bin"
    bin_orig = "binário precioso\n".encode("utf-8")
    destino2.write_bytes(bin_orig)
    raw = bytearray(gseu.read_bytes())
    hlen = int.from_bytes(raw[8:12], "little")
    ilen_off = 12 + hlen
    ilen = int.from_bytes(raw[ilen_off:ilen_off + 4], "little")
    bs = ilen_off + 4 + ilen
    hd = json.loads(raw[12:12 + hlen])
    blk = next(x for x in hd["blocks"] if x["codec"] == "zstd")
    raw[bs + blk["off"] + 3] ^= 0xFF
    tampered2 = root / "_adulterado2.seu"
    tampered2.write_bytes(bytes(raw))
    try:
        container.extract(tampered2, blk["path"], destino2)
        print("   FALHA: decode corrompido passou")
    except container.ArchiveError as e:
        intacto = destino2.read_bytes() == bin_orig
        sem_part = not (root / "precioso2.bin.part").exists()
        print(f"   decode falhou ({str(e)[:32]}…) → destino "
              f"{'intacto ✓' if intacto else 'APAGADO ✗'}, .part "
              f"{'limpo ✓' if sem_part else 'residual ✗'}")
    # teto padrão de 8 GiB (bloco forjado gigante é recusado antes de escrever)
    try:
        container.extract(gseu, "ok.txt", root / "_naodeve.txt",
                          max_size=1)
        print("   FALHA: max-size não recusou")
    except container.ArchiveError as e:
        print(f"   teto explícito → {e}")

    print("\n== 14) TEMPORÁRIO SEGURO — symlink e nome previsível ==")
    # (a) `<destino>.part` era nome previsível: symlink era seguido e o
    # arquivo-alvo era sobrescrito. Agora o temporário é `.nome.part`
    # aleatório (mkstemp + O_EXCL).
    victima = root / "vitima.txt"
    victima.write_text("conteudo da vitima\n")
    alvo = root / "_syu.txt"
    lig = root / "_syu.txt.part"
    lig.unlink(missing_ok=True)
    lig.symlink_to("vitima.txt")            # relativo, mesmo diretório
    try:
        o = container.extract(arc, "documentos/recibo_pagamento.txt", alvo)
        intacta = victima.read_text() == "conteudo da vitima\n"
        print(f"   symlink .part → vítima "
              f"{'intacta ✓' if intacta else 'SOBRESCRITA ✗'}, extração "
              f"{'ok ✓' if o.stat().st_size > 0 else 'falhou ✗'}")
    finally:
        lig.unlink(missing_ok=True)
        alvo.unlink(missing_ok=True)
    # (b) um `.part` pré-existente do usuário era destruído (truncado
    # e renomeado por cima). Agora é intocável.
    meupart = root / "_meu.part"
    meupart.write_text("arquivo do usuario\n")
    o = container.extract(arc, "documentos/recibo_pagamento.txt",
                          root / "_meu")
    sobrou = meupart.read_text() == "arquivo do usuario\n"
    print(f"   .part pré-existente do usuário: "
          f"{'preservado ✓' if sobrou else 'DESTRUÍDO ✗'}")
    meupart.unlink(missing_ok=True)
    (root / "_meu").unlink(missing_ok=True)

    print("\n== 15) PERMISSÕES E DESTINOS ESPECIAIS ==")
    # (a) sobrescrever destino 0600 mantém 0600 (o `open("wb")` antigo
    # preservava; afrouxar p/ 0644 em silêncio é efeito de segurança)
    sec = root / "_secreto.txt"
    sec.write_text("segredo\n")
    os.chmod(sec, 0o600)
    container.extract(arc, "documentos/recibo_pagamento.txt", sec)
    modo = os.stat(sec).st_mode & 0o777
    print(f"   sobrescreve 0600 → {oct(modo)} "
          f"{'✓ preservado' if modo == 0o600 else '✗ AFROUXADO'}")
    sec.unlink(missing_ok=True)
    # (b) destino que é symlink: substituído (alvo intocado)
    alvo_t = root / "_alvo.txt"
    alvo_t.write_text("ALVO ORIGINAL\n")
    lig2 = root / "_lig.txt"
    lig2.unlink(missing_ok=True)
    lig2.symlink_to("_alvo.txt")
    container.extract(arc, "documentos/recibo_pagamento.txt", lig2)
    print(f"   destino symlink → substituído: "
          f"{'✓' if not lig2.is_symlink() else '✗'}, alvo intacto: "
          f"{'✓' if alvo_t.read_text() == 'ALVO ORIGINAL\n' else '✗'}")
    lig2.unlink(missing_ok=True)
    alvo_t.unlink(missing_ok=True)
    # (c) destino que é diretório → ArchiveError claro
    ddir = root / "_ddest"
    ddir.mkdir(exist_ok=True)
    try:
        container.extract(arc, "documentos/recibo_pagamento.txt", ddir)
        print("   FALHA: diretório como destino não recusou")
    except container.ArchiveError as e:
        ok = "diretório" in str(e)
        print(f"   diretório como destino → ArchiveError "
              f"{'✓' if ok else '✗'}: {e}")
    ddir.rmdir()

    print("\n✔ demonstração completa.")


if __name__ == "__main__":
    main()
