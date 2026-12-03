#!/usr/bin/env python3
"""Verifica os vetores congelados do formato v1.0 final.

Contrato: vetores/contrato.json (fonte: vetores/gerar_vetores.py —
não regenerar os pacotes válidos). Testa:
  1. sha256 de cada pacote e de cada extração (byte a byte);
  2. recusa dos ataques pelo CÓDIGO estável (§7 da FORMATO_V1.md) —
     a mensagem é livre, o código é o contrato;
  3. semântica de destino da §5 (diretório, symlink, permissão).

Uso: python3 verificar_vetores.py   (≈42 checagens)
"""
from __future__ import annotations

import hashlib
import json
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from seuformato import container

AQUI = Path(__file__).resolve().parent
VET = AQUI / "vetores"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    contrato = json.loads((VET / "contrato.json").read_text())
    ok = fail = 0

    def check(name: str, cond: bool, extra: str = "") -> None:
        nonlocal ok, fail
        if cond:
            ok += 1
            print(f"  [{ok+fail:>2}] ok   {name}")
        else:
            fail += 1
            print(f"  [{ok+fail:>2}] FAIL {name} {extra}")

    tmp = Path(tempfile.mkdtemp(prefix="vetores_"))
    try:
        # ---- válidos: hash do arquivo + extração byte a byte ----
        for v in contrato["validos"]:
            p = VET / v["arquivo"]
            check(f"{v['arquivo']}: sha256 do arquivo",
                  sha256_bytes(p.read_bytes()) == v["sha256"])
            for m in v["membros"]:
                out = container.extract(str(p), m["path"],
                                        tmp / v["arquivo"] / m["path"],
                                        passphrase=v.get("passphrase"))
                got = sha256_bytes(out.read_bytes())
                check(f"{v['arquivo']}: {m['path']} ({m['codec']})",
                      got == m["sha256_out"],
                      f"esperado {m['sha256_out'][:16]}… "
                      f"obtido {got[:16]}…")

        # ---- ataques: recusados com o CÓDIGO documentado ----
        for a in contrato["ataques"]:
            p = VET / a["arquivo"]
            check(f"{a['arquivo']}: sha256 do arquivo",
                  sha256_bytes(p.read_bytes()) == a["sha256"])
            op = a["operacao"]
            membro = op.split()[1]
            pw = None
            if "passphrase=" in op:
                pw = op.split("passphrase=")[1].rstrip(")")
            try:
                container.extract(str(p), membro,
                                  tmp / a["arquivo"] / membro,
                                  passphrase=pw)
                check(f"{a['arquivo']}: recusado", False,
                      "— extração passou!")
            except container.ArchiveError as e:
                check(f"{a['arquivo']}: recusado ({a['codigo']})",
                      e.codigo == a["codigo"],
                      f"— esperado código {a['codigo']}, veio "
                      f"{e.codigo} «{e}»")

        # ---- §5: semântica de destino do extract ----
        fidel = VET / "v1_fidel.seu"
        alvo_dir = tmp / "dir_dest"
        alvo_dir.mkdir()
        try:
            container.extract(str(fidel), "texto.txt", alvo_dir)
            check("§5: diretório como destino recusado", False)
        except container.ArchiveError as e:
            check("§5: diretório como destino recusado",
                  e.codigo == "ERR_DEST", f"— veio {e.codigo} «{e}»")

        # destino existente com 0600: modo preservado na sobrescrita
        sec = tmp / "secreto.txt"
        sec.write_text("x\n")
        sec.chmod(0o600)
        container.extract(str(fidel), "texto.txt", sec)
        check("§5: 0600 preservado ao sobrescrever",
              stat.S_IMODE(sec.stat().st_mode) == 0o600
              and sec.read_bytes() != b"x\n")

        # destino symlink: substituído, alvo NÃO tocado
        alvo = tmp / "alvo.txt"
        alvo.write_text("ALVO ORIGINAL\n")
        lig = tmp / "lig.txt"
        lig.symlink_to(alvo)
        container.extract(str(fidel), "texto.txt", lig)
        check("§5: symlink substituído, alvo intacto",
              not lig.is_symlink()
              and alvo.read_text() == "ALVO ORIGINAL\n"
              and lig.read_text() != "ALVO ORIGINAL\n")

        # falha (membro inexistente) não toca o destino
        dest = tmp / "precioso.txt"
        dest.write_text("conteudo precioso\n")
        try:
            container.extract(str(fidel), "naoexiste.txt", dest)
            check("§5: falha preserva destino", False)
        except container.ArchiveError as e:
            check("§5: falha preserva destino (ERR_NOT_FOUND)",
                  e.codigo == "ERR_NOT_FOUND"
                  and dest.read_text() == "conteudo precioso\n",
                  f"— veio {e.codigo}")

        # nenhum temporário residual
        check("§5: sem .part residual",
              not list(tmp.glob(".*.part")))

        print(f"\n== {ok}/{ok+fail} passaram, {fail} falharam ==")
        return 1 if fail else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
