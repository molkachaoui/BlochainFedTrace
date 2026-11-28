"""Modèle commun (PyTorch) : petit réseau de neurones 10 -> 32 -> 16 -> 3.

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

import numpy as np
import torch
from torch import nn

from federated_learning.dataset import CLASSES, FEATURES

NamedParams = dict[str, np.ndarray]


class DiagnosisMLP(nn.Module):
    """Classifieur sain / lupus / polyarthrite à partir des 10 variables."""

    def __init__(self, n_features: int = len(FEATURES), n_classes: int = len(CLASSES)):
        super().__init__()
        self.fc1 = nn.Linear(n_features, 32)
        self.fc2 = nn.Linear(32, 16)
        self.fc3 = nn.Linear(16, n_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = torch.relu(self.fc1(x))
        x = torch.relu(self.fc2(x))
        return self.fc3(x)  # logits ; la softmax est dans la perte


def create_model(seed: int = 0) -> DiagnosisMLP:
    """Modèle initialisé de façon reproductible (même graine = mêmes poids)."""
    torch.manual_seed(seed)
    return DiagnosisMLP()


# Ordre fixe des tableaux : sert à passer de la liste Flower au dict nommé (D3).
PARAM_NAMES: list[str] = list(DiagnosisMLP().state_dict().keys())


def get_params(model: nn.Module) -> NamedParams:
    """Copie des poids en dict nommé de tableaux float32."""
    return {k: v.detach().cpu().numpy().astype(np.float32).copy()
            for k, v in model.state_dict().items()}


def set_params(model: nn.Module, params: NamedParams) -> None:
    """Charge un dict nommé dans le modèle (noms et formes doivent correspondre)."""
    state = {k: torch.as_tensor(np.asarray(v, dtype=np.float32)) for k, v in params.items()}
    model.load_state_dict(state, strict=True)


def params_to_list(params: NamedParams) -> list[np.ndarray]:
    """Dict nommé -> liste ordonnée selon PARAM_NAMES (format Flower)."""
    return [params[name] for name in PARAM_NAMES]


def list_to_params(arrays: list[np.ndarray]) -> NamedParams:
    """Liste Flower -> dict nommé (règle D3)."""
    if len(arrays) != len(PARAM_NAMES):
        raise ValueError(f"{len(arrays)} tableaux reçus, {len(PARAM_NAMES)} attendus")
    return {name: np.asarray(a, dtype=np.float32) for name, a in zip(PARAM_NAMES, arrays)}


def train(
    model: nn.Module,
    X: np.ndarray,
    y: np.ndarray,
    epochs: int = 5,
    lr: float = 0.01,
    batch_size: int = 32,
    seed: int = 0,
) -> float:
    """Entraînement local (Adam + entropie croisée). Retourne la perte moyenne finale."""
    torch.manual_seed(seed)
    Xt = torch.as_tensor(X, dtype=torch.float32)
    yt = torch.as_tensor(y, dtype=torch.long)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    loss_fn = nn.CrossEntropyLoss()
    model.train()
    last = 0.0
    for _ in range(epochs):
        order = torch.randperm(len(yt))
        total, count = 0.0, 0
        for start in range(0, len(yt), batch_size):
            idx = order[start:start + batch_size]
            optimizer.zero_grad()
            loss = loss_fn(model(Xt[idx]), yt[idx])
            loss.backward()
            optimizer.step()
            total += loss.item() * len(idx)
            count += len(idx)
        last = total / max(count, 1)
    return last


def macro_f1(y_true: np.ndarray, y_pred: np.ndarray, n_classes: int = len(CLASSES)) -> float:
    """F1 moyen sur les classes (chaque classe compte autant)."""
    scores = []
    for c in range(n_classes):
        tp = np.sum((y_pred == c) & (y_true == c))
        fp = np.sum((y_pred == c) & (y_true != c))
        fn = np.sum((y_pred != c) & (y_true == c))
        denom = 2 * tp + fp + fn
        scores.append(0.0 if denom == 0 else 2 * tp / denom)
    return float(np.mean(scores))


def predict_proba(params: NamedParams, X: np.ndarray) -> np.ndarray:
    """Probabilités des classes (softmax) pour des patients déjà nettoyés."""
    model = DiagnosisMLP()
    set_params(model, params)
    model.eval()
    with torch.no_grad():
        logits = model(torch.as_tensor(np.atleast_2d(X), dtype=torch.float32))
        return torch.softmax(logits, dim=1).numpy()


def evaluate(model: nn.Module, X: np.ndarray, y: np.ndarray) -> dict:
    """Perte, accuracy et F1 macro sur un jeu de test."""
    model.eval()
    with torch.no_grad():
        logits = model(torch.as_tensor(X, dtype=torch.float32))
        loss = nn.CrossEntropyLoss()(logits, torch.as_tensor(y, dtype=torch.long)).item()
        pred = logits.argmax(dim=1).numpy()
    return {
        "loss": float(loss),
        "accuracy": float(np.mean(pred == y)) if len(y) else 0.0,
        "f1": macro_f1(np.asarray(y), pred),
    }
