"""Minimo legale del fondo sociale: il 5% dell'incentivo maturato (con un margine), meno quanto già versato."""
from __future__ import annotations

from cer.comuni import come_dict, numero

# Si punta al 5% più un margine del 5%, per non restare sotto il minimo per un arrotondamento.
MARGINE_SOCIALE = 1.05
# Quota dell'incentivo maturato da inizio anno che per regolamento va al fondo sociale.
QUOTA_LEGALE = 0.05


def sociale_minimo(obs: dict) -> float:
    """Euro ancora da versare al fondo sociale per essere in regola col minimo legale (zero se già coperto)."""
    da_inizio_anno = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    dovuto = MARGINE_SOCIALE * QUOTA_LEGALE * numero(da_inizio_anno.get("incentivo_maturato"))
    return max(0.0, dovuto - numero(da_inizio_anno.get("sociale")))
