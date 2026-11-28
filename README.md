# FedTrace

Ancrage et vérification de la provenance d'un apprentissage fédéré pour le
diagnostic des maladies auto-immunes. Prototype pédagogique, données
**synthétiques uniquement** : aucun patient réel.

Trois cliniques entraînent ensemble un modèle sans partager leurs patients.
Après chaque round, la blockchain (Hyperledger Fabric) enregistre l'empreinte
de chaque contribution et du modèle global ; aucun diagnostic n'est rendu par
un modèle que le registre ne reconnaît pas, et toute explication modifiée
après coup est détectée.

## En 5 minutes : ce qu'il faut savoir

| Étape | Où | Ce qui se passe |
|---|---|---|
| 1. Entraînement local | `federated_learning/` | 3 cliniques, chacune avec ses patients synthétiques |
| 2. Ancrage des contributions | `traceability/anchoring_agent.py` | empreinte SHA-256 de chaque mise à jour, AVANT l'agrégation |
| 3. Agrégation robuste | `federated_learning/aggregation.py` | filtrage par la médiane : une clinique aberrante est écartée, et ce rejet est ancré |
| 4. Ancrage du modèle global | `traceability/anchoring_agent.py` | empreinte, stratégie, retenues / écartées, métriques, modèle parent |
| 5. Porte de certification | `traceability/certification.py` | diagnostic refusé si le modèle chargé n'est pas ancré |
| 6. Diagnostic + explication | `traceability/certification.py` | les deux empreintes sont ancrées ; l'explication reste hors chaîne |
| 7. Audit | `traceability/provenance.py`, `dashboard/` | arbre diagnostic → modèle → rounds → cliniques ; explication falsifiée détectée |

Registre : Hyperledger Fabric (3 organisations = 3 cliniques). Un registre
local chaîné (`blockchain/local_ledger.py`) fait exactement la même chose
sans Docker : **tout le projet fonctionne sans Fabric**, Fabric n'est
nécessaire que pour la démonstration sur un vrai réseau.

Documents : rapport et choix technologiques dans `docs/decisions.md`,
scénarios dans `docs/integration.md`, résultats dans `docs/resultats/`.

## Installation sur un nouveau PC (Windows, PowerShell)

Prérequis : [Python 3.11](https://www.python.org/downloads/release/python-3119/) (cocher « Add to PATH » ; `setup.ps1` le choisit même si une version plus récente est installée),
[Git](https://git-scm.com/), et pour les tests du contrat [Node.js 18+](https://nodejs.org/).

```powershell
git clone https://github.com/molkachaoui/BlochainFedTrace.git
cd BlochainFedTrace
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned    # une fois, si PowerShell bloque les scripts
.\setup.ps1 -All                                       # crée .venv et installe tout (~5 min, PyTorch)
.\.venv\Scripts\Activate.ps1
pytest                                                 # 76 tests Python (1 sauté sans Fabric)
cd blockchain\contracts\fedtrace; npm install; npm test; cd ..\..\..   # 8 tests du contrat
```

Linux / macOS : `python3.11 -m venv .venv && source .venv/bin/activate`, puis
`pip install -r requirements-common.txt -r federated_learning/requirements.txt -r traceability/requirements.txt`.

## Lancer la démonstration sans Fabric (registre local)

```powershell
python -m dashboard                      # ouvre http://localhost:8050
```

1. **Vue d'ensemble** : lancer 5 rounds, clinique C malveillante, « Filtrage par la médiane ».
2. **Cliniques, Serveur, Blockchain** : empreintes, rejet de la clinique C, transactions.
3. **Diagnostic et audit** : diagnostic accepté ; « Modèle falsifié » ou « entraîné hors
   fédération » refusé ; « Falsifier l'explication » détecté ; arbre de provenance ;
   « Arrêter le registre » puis « Redémarrer et rejouer la file ».

Autres commandes :

```powershell
python -m federated_learning.distributed demo --rounds 3   # 1 serveur + 3 cliniques dans 4 processus
python -m federated_learning.experiments                   # FedAvg vs stratégies robustes
python -m traceability.measures                            # mesures des 3 configurations
uvicorn backend.api:app --reload                           # API REST, documentation sur /docs
```

## Avec le vrai réseau Hyperledger Fabric (facultatif)

Prérequis supplémentaires : Docker Desktop avec WSL 2 et Ubuntu. Installation
pas à pas : `blockchain/fabric/README.md`. Ensuite, Docker Desktop lancé :

```powershell
.\lancer_demo.ps1        # démarre le réseau (3 cliniques), la passerelle, puis le dashboard
```

Preuves déjà obtenues sur Fabric : `docs/resultats/transactions_fabric.md`
(transactions réelles), `mesures_fabric.md`, `panne_fabric.md` (orderer arrêté
pendant un round, ancrages rejoués sans perte).

## Organisation du dépôt

| Dossier | Membre | Rôle |
|---|---|---|
| `common/` | les 3 | contrats partagés : formats, interface du registre, hook d'ancrage, stockage |
| `federated_learning/` | Membre 1 | données, modèle, cliniques, agrégation, Flower, attaques |
| `blockchain/` | Membre 2 | chaincode Fabric, passerelle, réseau, `BlockchainService`, `LocalLedger` |
| `traceability/` | Membre 3 | empreintes, pseudonymes, agent d'ancrage, file de reprise, certification, provenance, mesures |
| `backend/`, `dashboard/` | Membre 3 | API REST et interface d'audit |
| `tests/` | tous | 5 scénarios, API, processus distincts |
| `docs/` | tous | décisions D1 à D10, intégration, résultats |
| `storage/` | — | stockage hors chaîne (poids, explications, clés) : jamais versionné |

Le choix du registre se fait par variable : `FEDTRACE_LEDGER=local` (défaut) ou `real` (Fabric).
