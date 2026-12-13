"""Tabla de precios USD por millón de tokens, en un solo sitio, con fuente y fecha (A2).

Fuente: las páginas «Pricing» y «Prompt caching» de la documentación de Anthropic, leídas el
1-dic-2026: escritura de caché 1,25x (TTL 5 min) y 2x (TTL 1 h); lectura 0,05x en
Opus/Sonnet 5.5, 0,025x en Fable 5.1/5.2 y 0,1x en el resto. Un modelo que no esté aquí NO tiene precio:
su coste es null, nunca un valor inventado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PRICES_SOURCE = (
    "Anthropic documentation, Pricing and Prompt caching, read on 2026-12-01 (list prices, not the limits of a "
    "subscription)"
)
PRICES_DATE = "2026-12-01"
HAIKU_LONG_PROMPT = 100_000
WRITE_5M, WRITE_1H = 1.25, 2.0


@dataclass(frozen=True)
class Price:
    input: float  # USD por millón de tokens
    output: float
    cache_read_mult: float
    input_long: float | None = None  # solo Haiku 5.5 por encima de 100 k de prompt
    output_long: float | None = None


# (patrón sobre el id del modelo, precio); el primero que casa gana.
_TABLE: list[tuple[str, Price]] = [
    (r"fable-5", Price(8.0, 40.0, 0.025)),
    (r"opus-5", Price(4.0, 20.0, 0.05)),
    (r"sonnet-5", Price(2.0, 10.0, 0.05)),
    (r"haiku-5", Price(0.10, 0.50, 0.1, input_long=0.50, output_long=2.50)),
    (r"opus-4-8", Price(5.0, 25.0, 0.1)),
]
LONG_SUFFIX = ">100k"


def model_key(model: str, prompt_tokens: int) -> str:
    """Clave de modelo para el rollup: Haiku con prompt largo cuenta aparte porque su tarifa cambia."""
    if re.search(r"haiku-5", model) and prompt_tokens > HAIKU_LONG_PROMPT:
        return model + LONG_SUFFIX
    return model


def price_for(key: str) -> Price | None:
    base = key.removesuffix(LONG_SUFFIX)
    for pat, price in _TABLE:
        if re.search(pat, base):
            return price
    return None


def cost_usd(key: str, inp: int, cache_read: int, cc5: int, cc1: int, out: int, *, ttl: str = "actual") -> float | None:
    """Coste USD-equivalente. `ttl`: «actual» (con el desglose real 5m/1h), «5m» o «1h» (cota: todo a esa tarifa)."""
    p = price_for(key)
    if p is None:
        return None
    long_ = key.endswith(LONG_SUFFIX) and p.input_long is not None
    pin = p.input_long if long_ else p.input
    pout = p.output_long if long_ else p.output
    if ttl == "5m":
        c5, c1 = cc5 + cc1, 0
    elif ttl == "1h":
        c5, c1 = 0, cc5 + cc1
    else:
        c5, c1 = cc5, cc1
    total = (
        inp * pin
        + cache_read * pin * p.cache_read_mult
        + c5 * pin * WRITE_5M
        + c1 * pin * WRITE_1H
        + out * pout
    )
    return total / 1_000_000
