"""Client d'une clinique : entraînement local sur ses propres patients.

`HospitalClient` contient la logique (utilisée par la simulation du serveur).
`to_flower_client` l'emballe dans un client Flower pour une exécution réelle.

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

import numpy as np

from federated_learning.dataset import CLASSES, ClinicData
from federated_learning.model import (NamedParams, create_model, evaluate,
                                      get_params, list_to_params,
                                      params_to_list, set_params, train)

ATTACKS = ("label_flip", "noise")


class HospitalClient:
    """Une clinique. `attack` simule une clinique malveillante :

    - "label_flip" : elle s'entraîne avec des étiquettes décalées (sain -> lupus…) ;
    - "noise"      : elle renvoie des poids remplacés par du bruit fort.
    """

    def __init__(self, data: ClinicData, local_epochs: int = 5, lr: float = 0.01,
                 batch_size: int = 32, attack: str | None = None, seed: int = 0):
        if attack is not None and attack not in ATTACKS:
            raise ValueError(f"attaque inconnue : {attack!r} ({', '.join(ATTACKS)})")
        self.data = data
        self.clinic_id = data.clinic_id
        self.local_epochs = local_epochs
        self.lr = lr
        self.batch_size = batch_size
        self.attack = attack
        self.seed = seed
        self.model = create_model()
        # Paramètres de confidentialité déclarés, ancrés avec chaque contribution.
        # Ils décrivent le prototype : aucune confidentialité différentielle
        # n'est appliquée (limite à déclarer dans le rapport).
        self.privacy_parameters = {
            "method": "simulation",
            "differential_privacy": False,
            "secure_aggregation": False,
            "details": "entraînement local ; seuls les poids quittent la clinique, jamais les patients",
        }

    @property
    def num_samples(self) -> int:
        return len(self.data.y_train)

    def fit(self, global_params: NamedParams, round_id: int = 0) -> tuple[NamedParams, int]:
        """Part du modèle global, s'entraîne localement, renvoie (poids, nb patients)."""
        set_params(self.model, global_params)
        y = self.data.y_train
        if self.attack == "label_flip":
            y = (y + 1) % len(CLASSES)
        train(self.model, self.data.X_train, y, epochs=self.local_epochs, lr=self.lr,
              batch_size=self.batch_size, seed=self.seed + round_id)
        params = get_params(self.model)
        if self.attack == "noise":
            rng = np.random.default_rng(self.seed + round_id)
            params = {k: rng.normal(0, 10, v.shape).astype(np.float32) for k, v in params.items()}
        return params, self.num_samples

    def evaluate(self, global_params: NamedParams) -> tuple[dict, int]:
        """Évalue le modèle global sur le jeu de test de la clinique."""
        set_params(self.model, global_params)
        return evaluate(self.model, self.data.X_test, self.data.y_test), len(self.data.y_test)


def to_flower_client(client: HospitalClient):
    """Adaptateur Flower (NumPyClient). Flower transmet des listes : on les
    reconvertit en dict nommé avec PARAM_NAMES (règle D3)."""
    import flwr as fl

    class _FlowerClient(fl.client.NumPyClient):
        def get_parameters(self, config):
            return params_to_list(get_params(client.model))

        def fit(self, parameters, config):
            round_id = int(config.get("round_id", 0)) if config else 0
            params, n = client.fit(list_to_params(parameters), round_id)
            return params_to_list(params), n, {"clinic_id": client.clinic_id}

        def evaluate(self, parameters, config):
            metrics, n = client.evaluate(list_to_params(parameters))
            return metrics["loss"], n, {"accuracy": metrics["accuracy"], "f1": metrics["f1"]}

    return _FlowerClient()
