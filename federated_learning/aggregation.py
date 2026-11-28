"""Stratégies d'agrégation : FedAvg et stratégies robustes (médiane, trimmed mean, Krum).

Fonctions pures sur des dicts nommés (numpy uniquement). C'est le serveur
(federated_server.py) qui appelle le hook AVANT et APRÈS l'agrégation.

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

NamedParams = dict[str, np.ndarray]
Updates = dict[str, tuple[NamedParams, int]]  # clinic_id -> (paramètres, nb d'échantillons)


@dataclass
class AggregationResult:
    params: NamedParams
    accepted: list[str]                     # clinic_id retenues
    rejected: list[str] = field(default_factory=list)  # clinic_id écartées


def _weighted_mean(updates: Updates, clinics: list[str]) -> NamedParams:
    total = sum(updates[c][1] for c in clinics)
    names = updates[clinics[0]][0].keys()
    return {
        k: sum(updates[c][0][k] * (updates[c][1] / total) for c in clinics).astype(np.float32)
        for k in names
    }


def _stack(updates: Updates, name: str) -> np.ndarray:
    return np.stack([p[name] for p, _ in updates.values()])


def fedavg(updates: Updates) -> AggregationResult:
    """Moyenne pondérée par le nombre de patients. Aucune protection."""
    clinics = sorted(updates)
    return AggregationResult(_weighted_mean(updates, clinics), clinics)


def median(updates: Updates) -> AggregationResult:
    """Médiane coordonnée par coordonnée. Résiste à une minorité de tricheurs."""
    names = next(iter(updates.values()))[0].keys()
    params = {k: np.median(_stack(updates, k), axis=0).astype(np.float32) for k in names}
    return AggregationResult(params, sorted(updates))


def trimmed_mean(updates: Updates, trim: int = 1) -> AggregationResult:
    """Pour chaque coordonnée, retire les `trim` plus grandes et plus petites valeurs.

    Avec 3 cliniques et trim=1, équivaut à la médiane.
    """
    n = len(updates)
    if n - 2 * trim < 1:
        raise ValueError(f"trim={trim} trop grand pour {n} cliniques")
    names = next(iter(updates.values()))[0].keys()
    params = {}
    for k in names:
        values = np.sort(_stack(updates, k), axis=0)
        params[k] = values[trim:n - trim].mean(axis=0).astype(np.float32)
    return AggregationResult(params, sorted(updates))


def _flatten(params: NamedParams) -> np.ndarray:
    return np.concatenate([params[k].ravel() for k in sorted(params)])


def krum(updates: Updates, f: int = 1) -> AggregationResult:
    """Multi-Krum : écarte les `f` mises à jour les plus éloignées des autres.

    Score d'une clinique = somme des distances² à ses plus proches voisines
    (n - f - 2 en théorie, au moins 1 ici car on n'a que 3 cliniques).
    Les n - f meilleures sont moyennées (pondérées), les autres rejetées.
    """
    clinics = sorted(updates)
    n = len(clinics)
    if n - f < 1:
        raise ValueError(f"f={f} trop grand pour {n} cliniques")
    vectors = {c: _flatten(updates[c][0]) for c in clinics}
    neighbours = max(1, n - f - 2)
    scores = {}
    for c in clinics:
        dists = sorted(float(np.sum((vectors[c] - vectors[o]) ** 2)) for o in clinics if o != c)
        scores[c] = sum(dists[:neighbours])
    ranked = sorted(clinics, key=lambda c: (scores[c], c))
    accepted, rejected = sorted(ranked[:n - f]), sorted(ranked[n - f:])
    return AggregationResult(_weighted_mean(updates, accepted), accepted, rejected)


def update_distances(updates: Updates, reference: NamedParams | None = None) -> dict[str, float]:
    """Distance euclidienne de chaque mise à jour à une référence (arrondie).

    Par défaut la référence est la médiane des mises à jour : elle reste
    honnête même quand la stratégie (FedAvg) a été tirée par le tricheur.
    """
    if reference is None:
        reference = median(updates).params
    ref = _flatten(reference)
    return {c: round(float(np.linalg.norm(_flatten(p) - ref)), 4)
            for c, (p, _) in sorted(updates.items())}


SUSPECT_FACTOR = 2.5


def flag_outliers(distances: dict[str, float], factor: float = SUSPECT_FACTOR) -> list[str]:
    """Cliniques suspectes : distance à la médiane > `factor` x la distance médiane.

    Sert à l'audit quand la stratégie (médiane, FedAvg) ne désigne personne.
    Seuil 2,5 choisi sur nos scénarios (docs/decisions.md, D8) : en non-IID
    honnête le rapport max/médiane reste sous 2, une clinique qui envoie du
    bruit dépasse 100, des étiquettes inversées dépassent 3 dès le round 3.
    """
    if len(distances) < 3:
        return []
    ref = float(np.median(list(distances.values())))
    if ref <= 0:
        return []
    return sorted(c for c, d in distances.items() if d > factor * ref)


def median_filter(updates: Updates, factor: float = SUSPECT_FACTOR) -> AggregationResult:
    """Filtrage par la médiane (stratégie robuste retenue, D9).

    1. distance de chaque mise à jour à la médiane coordonnée par coordonnée ;
    2. les cliniques aberrantes (flag_outliers) sont ÉCARTÉES, nommément :
       leur rejet est ancré avec le modèle (preuve d'exclusion) ;
    3. FedAvg pondéré sur les contributions retenues : aucune donnée honnête
       n'est gaspillée, contrairement à Krum qui écarte toujours f cliniques.
    """
    rejected = flag_outliers(update_distances(updates), factor)
    accepted = sorted(c for c in updates if c not in rejected)
    return AggregationResult(_weighted_mean(updates, accepted), accepted, rejected)


STRATEGIES = {
    "fedavg": fedavg,
    "median": median,
    "median_filter": median_filter,
    "trimmed_mean": trimmed_mean,
    "krum": krum,
}


def aggregate(updates: Updates, strategy: str = "fedavg") -> AggregationResult:
    """Applique la stratégie nommée (voir STRATEGIES)."""
    if strategy not in STRATEGIES:
        raise ValueError(f"stratégie inconnue : {strategy!r} ({', '.join(STRATEGIES)})")
    if not updates:
        raise ValueError("aucune mise à jour à agréger")
    return STRATEGIES[strategy](updates)
