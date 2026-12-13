"""Los formatos de token que la guarda conoce, y los marcadores de la documentación, que no son secretos."""
from __future__ import annotations

import pytest

from harness.context.continuity import redact_known_secrets
from harness.governance.secrets_scan import scan_inline_secrets


def test_los_tokens_nuevos_de_github_se_detectan_y_se_tapan():
    token = "github" + "_pat_" + "1" * 22 + "_" + "a" * 59
    assert scan_inline_secrets(f"GITHUB_TOKEN={token}") == ["GitHub token"]
    assert token not in redact_known_secrets(f"usa {token} y sigue")


@pytest.mark.parametrize("marker", [
    "YOUR_GITHUB_TOKEN_GOES_HERE", "YOUR-ACCESS-TOKEN-GOES-HERE", "your_access_token_goes_here", "<your_access_token_goes_here>",
    "x" * 32, "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx", "XXXXXXXXXXXXXXXXXXXXXXXX", "ghx_xxxxxxxxxxxxxxxxxxxxxxxx", "." * 24,
])
def test_un_marcador_de_documentacion_no_es_un_bearer(marker):
    assert scan_inline_secrets(f'curl -H "Authorization: Bearer {marker}" https://api.example.com') == []


@pytest.mark.parametrize("value", ["d" * 40, "xxxx" + "d" * 30, "a1b2" * 8, "yourself" + "9" * 20])
def test_un_bearer_con_otro_valor_se_detecta(value):
    assert scan_inline_secrets(f"Authorization: Bearer {value}") == ["Bearer token"]
