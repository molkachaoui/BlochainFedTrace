# Réseau Hyperledger Fabric de FedTrace (décision D5)

Trois pièces, chacune remplaçable sans toucher aux autres modules :

| Pièce | Où | Rôle |
|---|---|---|
| Réseau | WSL Ubuntu + Docker | 3 organisations (Org1 = clinic_A, Org2 = clinic_B, Org3 = clinic_C), un orderer Raft, canal `fedtrace` |
| Chaincode | `blockchain/contracts/fedtrace` | Règles d'ancrage : ajout seul, doublons refusés, une clinique n'ancre que ses propres contributions, provenance, historique |
| Passerelle | `blockchain/gateway` (Node.js, Windows) | API REST locale ; signe avec l'identité de la clinique concernée |
| Client Python | `blockchain/blockchain_service.py` | `LedgerService` qui appelle la passerelle |

## Installation (une seule fois)

Dans WSL Ubuntu (Docker Desktop doit avoir l'intégration WSL activée pour Ubuntu) :

```bash
mkdir -p ~/fabric && cd ~/fabric
curl -sSLO https://raw.githubusercontent.com/hyperledger/fabric/main/scripts/install-fabric.sh
chmod +x install-fabric.sh
./install-fabric.sh --fabric-version 2.5.16 --ca-version 1.5.17 binary samples docker
```

Dans PowerShell, à la racine du projet :

```powershell
cd blockchain\gateway; npm install; cd ..\..
cd blockchain\contracts\fedtrace; npm install; cd ..\..\..
```

## Démarrer pour une démo

1. Lancer Docker Desktop.
2. Dans WSL Ubuntu :
   ```bash
   cd /mnt/c/<chemin du dépôt>/blockchain/fabric    # ex. /mnt/c/Users/moi/BlochainFedTrace/blockchain/fabric
   bash fedtrace_network.sh up      # ~3 à 5 minutes
   ```
3. Dans PowerShell, démarrer la passerelle :
   ```powershell
   $env:FABRIC_TEST_NETWORK = "\\wsl.localhost\Ubuntu\home\<utilisateur WSL>\fabric\fabric-samples\test-network"
   node blockchain\gateway\server.js
   ```
4. Dans un autre PowerShell, basculer FedTrace sur Fabric :
   ```powershell
   $env:FEDTRACE_LEDGER = "real"
   $env:FEDTRACE_GATEWAY_URL = "http://localhost:3000"
   pytest blockchain/tests -k vraie_passerelle    # test sur le vrai réseau
   ```

Arrêter : `bash fedtrace_network.sh down` (efface aussi le registre).
Modifier le chaincode : `CC_VERSION=1.1 CC_SEQUENCE=2 bash fedtrace_network.sh deploy`.

## Tests sans réseau

- Chaincode : `cd blockchain/contracts/fedtrace; npm install; npm test`
- Python : `pytest blockchain` (une fausse passerelle imite l'API).

## Dashboard de présentation

Tout en une commande (PowerShell, à la racine du projet, Docker Desktop lancé) :

```powershell
.\lancer_demo.ps1
```

Le script démarre le réseau s'il ne tourne pas, lance la passerelle dans une
nouvelle fenêtre, puis ouvre http://localhost:8050. Sans Fabric, le dashboard
bascule automatiquement sur le registre local (doublure).
