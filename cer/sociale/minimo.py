"""Minimo legale del fondo sociale: il 5% dell'incentivo maturato (con un margine), meno quanto già versato."""
from __future__ import annotations

from cer.comuni import _d, numero

MARGINE_SOCIALE = 1.05
QUOTA_LEGALE = 0.05


def sociale_minimo(obs: dict) -> float:
    ytd = _d(_d(obs.get("cer")).get("year_to_date"))
    dovuto = MARGINE_SOCIALE * QUOTA_LEGALE * numero(ytd.get("incentivo_maturato"))
    return max(0.0, dovuto - numero(ytd.get("sociale")))
