"""Logica matching condivisa: aggregazione per-utente, margin, borderline."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List, Optional


def user_min_distances(dists: List[float], labels: List[str]) -> Dict[str, float]:
    """Min distanza per utente (non per singola foto)."""
    out: Dict[str, float] = {}
    for d, name in zip(dists, labels):
        cur = out.get(name)
        if cur is None or d < cur:
            out[name] = float(d)
    return out


def vincitore(voti: Iterable[Optional[str]], richiesti: int,
              vantaggio: int) -> str:
    """Nome con almeno `richiesti` voti e `vantaggio` sul secondo, o ""."""
    primi = Counter(v for v in voti if v).most_common(2)
    if not primi or primi[0][1] < richiesti:
        return ""
    if len(primi) > 1 and primi[0][1] - primi[1][1] < vantaggio:
        return ""
    return primi[0][0]


def decide_match(
    user_dists: Dict[str, float],
    threshold: float,
    margin: float,
    *,
    borderline_ratio: float = 0.85,
) -> Optional[Dict[str, Any]]:
    """Decide match con soglia assoluta + margin tra 1° e 2° candidato."""
    if not user_dists:
        return None
    ranked = sorted(user_dists.items(), key=lambda x: x[1])
    best_user, best_dist = ranked[0]
    second_user, second_dist = (
        ranked[1] if len(ranked) > 1 else (None, float("inf"))
    )
    margin_actual = second_dist - best_dist
    borderline = best_dist > threshold * borderline_ratio or (
        len(ranked) > 1 and margin_actual < margin * 1.5
    )
    base: Dict[str, Any] = {
        "distance": best_dist,
        "best_user": best_user,
        "second_user": second_user,
        "second_distance": second_dist if second_user else None,
        "margin": margin_actual,
        "borderline": borderline,
    }
    if best_dist > threshold:
        return {"match": False, "reject_reason": "threshold", **base}
    if len(ranked) > 1 and margin_actual < margin:
        return {"match": False, "reject_reason": "margin", **base}
    return {"match": True, "nome": best_user, **base}
