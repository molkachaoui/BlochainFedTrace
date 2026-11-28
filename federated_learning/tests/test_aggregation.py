"""Tests des stratégies d'agrégation (numpy uniquement)."""
import numpy as np
import pytest

from federated_learning import aggregation as agg


def _upd(value, n=100):
    return {"w": np.full((2, 2), value, dtype=np.float32), "b": np.full(2, value, dtype=np.float32)}, n


def test_fedavg_pondere_par_nombre_de_patients():
    res = agg.fedavg({"clinic_A": _upd(0.0, 100), "clinic_B": _upd(3.0, 200)})
    np.testing.assert_allclose(res.params["w"], 2.0)
    assert res.accepted == ["clinic_A", "clinic_B"] and res.rejected == []


def test_fedavg_suit_un_tricheur():
    res = agg.fedavg({"clinic_A": _upd(1.0), "clinic_B": _upd(1.0), "clinic_C": _upd(1000.0)})
    assert res.params["w"].mean() > 300


@pytest.mark.parametrize("strategy", ["median", "trimmed_mean", "krum"])
def test_robustes_ignorent_un_tricheur(strategy):
    updates = {"clinic_A": _upd(1.0), "clinic_B": _upd(1.2), "clinic_C": _upd(1000.0)}
    res = agg.aggregate(updates, strategy)
    assert 0.9 <= res.params["w"].mean() <= 1.3


def test_krum_rejette_la_clinique_eloignee():
    updates = {"clinic_A": _upd(1.0), "clinic_B": _upd(1.2), "clinic_C": _upd(1000.0)}
    res = agg.krum(updates, f=1)
    assert res.rejected == ["clinic_C"]
    assert res.accepted == ["clinic_A", "clinic_B"]


def test_trimmed_mean_trop_de_coupe():
    with pytest.raises(ValueError):
        agg.trimmed_mean({"clinic_A": _upd(1.0), "clinic_B": _upd(2.0)}, trim=1)


def test_types_et_noms_conserves():
    res = agg.aggregate({"clinic_A": _upd(1.0), "clinic_B": _upd(2.0)}, "fedavg")
    assert set(res.params) == {"w", "b"}
    assert all(v.dtype == np.float32 for v in res.params.values())


def test_strategie_inconnue_ou_vide():
    with pytest.raises(ValueError):
        agg.aggregate({"clinic_A": _upd(1.0)}, "autre")
    with pytest.raises(ValueError):
        agg.aggregate({}, "fedavg")


def test_distances_reperent_la_clinique_aberrante():
    updates = {"clinic_A": _upd(1.0), "clinic_B": _upd(1.2), "clinic_C": _upd(1000.0)}
    res = agg.median(updates)
    d = agg.update_distances(updates, res.params)
    assert max(d, key=d.get) == "clinic_C"
    assert d["clinic_C"] > 100 * d["clinic_A"]


def test_median_filter_ecarte_nommement_le_tricheur():
    from federated_learning.aggregation import median_filter
    rng = np.random.default_rng(0)
    base = {"w": np.ones((4, 4), dtype=np.float32)}
    ups = {c: ({"w": base["w"] + rng.normal(0, 0.01, (4, 4)).astype(np.float32)}, 100)
           for c in ("clinic_A", "clinic_B")}
    ups["clinic_C"] = ({"w": np.full((4, 4), 50.0, dtype=np.float32)}, 100)
    res = median_filter(ups)
    assert res.rejected == ["clinic_C"] and res.accepted == ["clinic_A", "clinic_B"]
    assert np.abs(res.params["w"] - 1).max() < 0.05
    honest = {c: ups[c] for c in ("clinic_A", "clinic_B")}
    honest["clinic_C"] = ({"w": base["w"] + 0.005}, 100)
    assert median_filter(honest).rejected == []         # aucun faux rejet


def test_flag_outliers_signale_la_clinique_aberrante():
    from federated_learning.aggregation import flag_outliers
    assert flag_outliers({"clinic_A": 1.5, "clinic_B": 1.4, "clinic_C": 300.0}) == ["clinic_C"]
    assert flag_outliers({"clinic_A": 4.6, "clinic_B": 3.8, "clinic_C": 6.6}) == []   # non-IID honnête
    assert flag_outliers({"clinic_A": 1.0, "clinic_B": 9.0}) == []                      # trop peu de cliniques
