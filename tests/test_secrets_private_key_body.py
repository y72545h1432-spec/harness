"""Bloque de clave privada: salta con material de clave detrás de la cabecera, no con la cabecera sola.

Antes: el patrón `BEGIN (RSA|EC|...|PRIVATE) KEY` (1) saltaba con la cabecera suelta de una prueba (falso positivo que
bloqueaba todo push del repo) y (2) NO veía las cabeceras RSA ni OPENSSH de clave privada (falso negativo).
Las cabeceras se arman por partes para que este fichero no dispare la guarda de escritura.
"""

import base64
import os
import time

import pytest

from harness.governance.secrets_scan import scan_inline_secrets

LABEL = "Private key block"
DASH = "-" * 5


def hdr(kind: str = "", end: bool = False, block: bool = False) -> str:
    word = "END" if end else "BEGIN"
    return f"{DASH}{word} {kind}PRIV" + "ATE KEY" + (" BLOCK" if block else "") + DASH


def _body(n: int = 3) -> str:
    return "\n".join(base64.b64encode(os.urandom(48)).decode() for _ in range(n))


@pytest.mark.parametrize("kind", ["", "RSA ", "EC ", "DSA ", "OPENSSH ", "ENCRYPTED "])
def test_detecta_clave_con_material(kind):
    pem = f"{hdr(kind)}\n{_body()}\n{hdr(kind, end=True)}\n"
    assert LABEL in scan_inline_secrets(pem)


def test_detecta_pgp_private_key_block():
    pem = f"{hdr('PGP ', block=True)}\n\n{_body()}\n{hdr('PGP ', end=True, block=True)}"
    assert LABEL in scan_inline_secrets(pem)


def test_detecta_rsa_cifrada_con_cabeceras():
    pem = (f"{hdr('RSA ')}\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0123456789ABCDEF\n\n"
           f"{_body()}\n{hdr('RSA ', end=True)}")
    assert LABEL in scan_inline_secrets(pem)


def test_detecta_clave_en_salida_de_git_log_p():
    lines = [f"+{ln}" for ln in (hdr("OPENSSH ") + "\n" + _body()).splitlines()]
    assert LABEL in scan_inline_secrets("diff --git a/k b/k\n" + "\n".join(lines))


@pytest.mark.parametrize("text", [
    f"(tmp_path / 'pem.txt').write_text('{hdr()}', encoding='utf-8')",
    f"if '{DASH}BEGIN ' in text or _AWS_RE.search(text):",
    f"{hdr()}\n{hdr(end=True)}",
    f"+    \"(tmp_path / 'pem.txt').write_text('{hdr()}', encoding='utf-8')\\n\"",
    f"{DASH}BEGIN PUBLIC KEY{DASH}\n" + "QUJD" * 20,
])
def test_no_salta_sin_material_de_clave(text):
    assert LABEL not in scan_inline_secrets(text)


def test_latencia_p90_bajo_50ms_en_texto_grande():
    blob = ("línea normal de código con BEGIN y KEY sueltos " * 40 + "\n") * 2000
    times = []
    for _ in range(10):
        t = time.perf_counter()
        scan_inline_secrets(blob[:200_000])
        times.append((time.perf_counter() - t) * 1000)
    times.sort()
    assert times[8] < 50
