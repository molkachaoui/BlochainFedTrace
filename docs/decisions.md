# Journal des décisions

| ID | Décision | Statut |
|---|---|---|
| D1 | Python 3.11, venv, pytest ; dépendances par module | adoptée |
| D2 | Règle canonique d'empreinte (ci-dessous) | adoptée — figée |
| D3 | Paramètres toujours en dict nommé, sauvegardés en `.npz` | adoptée |
| D4 | Stockage hors chaîne selon `common/paths.py` | adoptée |
| D5 | Plateforme blockchain : Hyperledger Fabric (voir analyse) | adoptée |
| D6 | Jeu de données médical : synthétique (`federated_learning/dataset.py`) | adoptée |
| D7 | Stratégie d'agrégation robuste : médiane coordonnée par coordonnée | adoptée |
| D10 | Cliniques en processus distincts (Flower) ; panne réelle de Fabric testée | adoptée |
| D9 | Stratégie robuste retenue : filtrage par la médiane (remplace D7 par défaut) | adoptée |
| D8 | Compléments d'interface (champs facultatifs, hook initial, cliniques suspectes, règles du chaincode) | adoptée |

## D8 — Compléments d'interface (rétrocompatibles)
Ajouts qui ne cassent aucun enregistrement existant :
- `ContributionRecord.update_ref` et `GlobalModelRecord.model_ref` (facultatifs) :
  référence hors chaîne `storage://…` des poids, comme au §7 du cahier des charges ;
- `DiagnosisRecord.validation_status` accepte `"certified"` (le modèle utilisé
  était certifié au moment du diagnostic) ;
- hook facultatif `on_initial_model(params)` : le serveur l'appelle avant le
  round 1, l'agent ancre le modèle initial (racine de la provenance) ;
- métriques du modèle : `eval_set` (jeu d'évaluation) et `suspects` (clinique
  dont la distance à la médiane dépasse 2,5 fois la distance médiane). Seuil
  mesuré : rapport max / médiane < 2 en non-IID honnête, > 100 pour du bruit,
  > 3 dès le round 3 pour des étiquettes inversées ;
- règles du chaincode : modèle global écrit seulement par l'organisation du
  serveur d'agrégation (Org1MSP dans le prototype) ; diagnostic écrit par
  l'organisation de sa clinique et seulement sur un modèle ancré ; champs
  obligatoires, types, champs inconnus refusés, enregistrement limité à 8 Ko
  (des poids complets ne passent pas). `LocalLedger` applique les mêmes règles
  de parent et de modèle certifié ;
- pseudonymes : HMAC-SHA256, clé `FEDTRACE_PSEUDO_KEY` ou `storage/secrets/pseudo_key`.

## D2 — Règle canonique d'empreinte
- Paramètres : dict de tableaux nommés ; noms triés alphabétiquement ;
  chaque tableau converti en float32 little-endian contigu ;
  pour chacun : SHA-256 sur nom, `\0`, forme, `\0`, octets bruts.
- JSON (explications) : clés triées, sans espaces (`separators=(",", ":")`), UTF-8.
- Implémentation de référence : `traceability/hashing.py`.

## D3 — Conséquence pour Flower
Flower transmet une liste ordonnée de tableaux. Le Membre 1 la reconvertit
en dict avec les noms du `state_dict` PyTorch (ordre fixe) avant toute
sauvegarde ou appel au hook.

## D6 — Jeu de données synthétique
- Aucune donnée de patient réel : les patients sont générés avec une graine
  fixe (`federated_learning/dataset.py`, `generate_synthetic`).
- 3 classes : sain, lupus, polyarthrite rhumatoïde ; 10 variables (âge, sexe,
  ANA, anti-dsDNA, FR, anti-CCP, CRP, VS, C3, C4) et ~2 % de valeurs manquantes.
- Mode réaliste (par défaut) : sous-groupes atypiques (ANA positif chez des
  sains, lupus anti-dsDNA négatif, PR séronégative…) et 5 % d'erreurs de
  diagnostic. Un modèle centralisé plafonne vers 87 % d'accuracy, contre
  99,7 % avec les profils « de manuel » (`realistic=False`).
- Nettoyage par constantes fixes (valeur normale pour les manquants, bornes
  physiologiques, mise à l'échelle [0, 1]) : identique dans chaque clinique.
- Partition en `clinic_A`, `clinic_B`, `clinic_C` : `iid` ou `non_iid`
  (Dirichlet, paramètre `alpha`), puis séparation entraînement/test 80/20.
- Écarté : le jeu public « Diagnosis of rheumatic and autoimmune diseases »
  (vrais patients, contraire à la règle du README). L'interface
  `load_clinic_datasets` permet d'ajouter une autre source plus tard.

## D7 — Agrégation robuste : la médiane
Stratégie retenue : `median` (`federated_learning/aggregation.py`). FedAvg reste
la référence de comparaison ; Krum et trimmed mean restent disponibles.

Résultats figés (10 rounds, graines fixes, `docs/resultats/`) — accuracy au
dernier round :

| Scénario | FedAvg | Médiane | Krum |
|---|---|---|---|
| Normal (IID) | 88,7 % | 88,5 % | 87,8 % |
| clinic_C envoie du bruit (IID) | 26,5 % | 88,3 % | 88,3 % |
| clinic_C fausses étiquettes (non-IID) | 53,8 % | 87,2 % | 86,0 % |

Pourquoi la médiane :
- elle résiste aux deux attaques testées, au même niveau que Krum ;
- en scénario normal, elle ne perd rien face à FedAvg (88,5 % contre 88,7 %) ;
- Krum (f = 1) rejette **toujours** une clinique, même honnête : dans le
  scénario normal, `clinic_C` est écartée à chaque round, ce qui gaspille un
  tiers des données et fausse la traçabilité (une clinique honnête apparaît
  « rejetée » dans le registre) ;
- avec seulement 3 cliniques, Krum est hors de son cadre théorique
  (il suppose n > 2f + 2) et le trimmed mean (trim = 1) se réduit à la médiane.

Limites connues :
- la médiane ne désigne pas de clinique rejetée : `rejected` reste vide. La
  détection d'une clinique suspecte devra se faire par l'audit (distance de
  sa mise à jour à la médiane des contributions), pas par l'agrégation ;
- en non-IID avec fausses étiquettes, la médiane chute au round 1 (27 %) puis
  se rétablit dès le round 3 ; Krum converge plus vite dans ce cas ;
- elle tolère au plus une clinique malveillante sur trois.

Reproduire : `python -m federated_learning.experiments --save docs/resultats`.

## D5 — Critères de choix du registre (section 7)
Permissionné ou public ; gestion des identités ; règles de validation ;
coût et débit par round ; lecture de l'historique d'une clé ; effort
d'installation. Fabric offre nativement identités fortes et `GetHistoryForKey`
mais s'installe lourdement ; Ethereum + Hardhat est léger mais l'historique
doit être reconstruit depuis les événements. Grâce à `LedgerService`, ce choix
ne modifie le code d'aucun autre module.

### Analyse pour FedTrace (adoptée : Hyperledger Fabric)

| Critère | Hyperledger Fabric | Ethereum (Hardhat + Web3.py) |
|---|---|---|
| Participants | Consortium fermé de cliniques : c'est le modèle natif (permissionné) | Conçu pour un réseau ouvert ; un réseau privé reste techniquement « public » entre ses nœuds |
| Identité des cliniques | Certificat X.509 par organisation (MSP) : chaque écriture est signée par `clinic_A`, `clinic_B`… | Une adresse = une clé ; le lien adresse → clinique est à coder dans le contrat |
| Qui peut écrire | Politique d'endossement : une écriture doit être validée par 2 cliniques sur 3, ni le serveur ni une clinique seule ne peut falsifier le registre | Toute adresse peut appeler le contrat ; contrôle d'accès à écrire soi-même |
| Données de santé | Seules des empreintes sont ancrées ; collections privées disponibles si besoin | Tout ce qui est écrit est lisible par tous les nœuds |
| Coût | Aucun « gas », aucune cryptomonnaie | Gas fictif en local, mais notion de crypto à expliquer dans le rapport |
| Historique et provenance | `GetHistoryForKey` natif : audit d'une clé direct | À reconstruire depuis les événements émis |
| Installation sur le PC | Docker + WSL2 Ubuntu (déjà présents), 16 Go de RAM suffisent ; `test-network` officiel, ~3 Go de RAM | Node 22 déjà présent, une commande ; nettement plus simple |
| Accès depuis Python | Pas de SDK Python maintenu : passerelle Node.js (`@hyperledger/fabric-gateway`) exposant une petite API REST appelée par `BlockchainService` | `web3.py` direct |
| Effort estimé | Plus élevé (réseau à 3 organisations, chaincode, passerelle) | Faible |

**Recommandation : Fabric.** Le problème de FedTrace est un consortium de
cliniques identifiées qui doivent se faire mutuellement confiance sur ce qui a
servi à fabriquer chaque modèle. Fabric répond à cela par construction :
identité par clinique, endossement multi-cliniques (le serveur d'agrégation ne
peut pas réécrire l'histoire seul), historique natif d'une clé, et aucun lien
avec une cryptomonnaie. Ethereum serait plus rapide à installer mais
obligerait à recoder identités et contrôle d'accès, et son modèle « public »
est un contre-argument dans un rapport sur des données de santé.

Architecture prévue :
- réseau `fabric-samples/test-network` dans WSL2 : Org1, Org2 + `addOrg3`
  = `clinic_A`, `clinic_B`, `clinic_C`, un orderer Raft, un canal `fedtrace` ;
- chaincode en JavaScript (`blockchain/contracts/`) : `registerContribution`,
  `registerGlobalModel`, `registerDiagnosis`, lectures et `getHistory`, refus
  des doublons ; politique d'endossement `MAJORITY` ;
- passerelle Node.js (REST local) + `BlockchainService` en Python qui
  l'appelle ; `LocalLedger` reste la doublure (`FEDTRACE_LEDGER=local`).

Détection du tricheur : la médiane (D7) ne désigne aucune clinique. Le serveur
peut mettre dans `metrics` du `GlobalModelRecord` la distance de chaque mise à
jour à la médiane des contributions (champ libre, sans modifier `common/`). Une fois ancrée,
cette mesure est infalsifiable et l'audit repère la clinique aberrante.

Risques : installation plus longue (prévoir une journée) et Docker Desktop à
démarrer avant chaque démo. Repli si Fabric bloque : Ethereum local, sans
changer le reste du code grâce à `LedgerService`.

## D9 — Filtrage par la médiane : un rejet nommé et ancré
Le cahier des charges (§6, §9) exige une **preuve d'exclusion** : la contribution
aberrante doit être écartée et ce rejet ancré. La médiane (D7) neutralise le
tricheur sans le nommer (`rejected` vide). Stratégie retenue : `median_filter`
(`federated_learning/aggregation.py`) :
1. distance de chaque mise à jour à la médiane coordonnée par coordonnée ;
2. clinique écartée si sa distance dépasse 2,5 fois la distance médiane ;
3. FedAvg pondéré sur les contributions retenues.

Résultats (10 rounds, `docs/resultats/resume.csv`) — accuracy au dernier round :

| Scénario | FedAvg | Médiane | Filtrage médiane | Krum |
|---|---|---|---|---|
| Normal (IID) | 88,7 % | 88,5 % | 88,7 % | 87,8 % |
| clinic_C envoie du bruit | 26,5 % | 88,3 % | 88,3 % | 88,3 % |
| clinic_C fausses étiquettes (non-IID) | 53,8 % | 87,2 % | 85,7 % | 86,0 % |

- aucun faux rejet en scénario normal (0 round sur 10), contrairement à Krum ;
- bruit : clinic_C écartée à chaque round ; fausses étiquettes : écartée dès le round 2 ;
- limites : seuil empirique, au plus une clinique malveillante sur trois, une
  attaque discrète (sous le seuil) passe et reste seulement visible dans les distances ancrées.

## Performance sur Fabric
- Contributions d'un round ancrées **en parallèle** (une identité par clinique) :
  elles entrent dans le même bloc.
- Provenance en un seul appel (`GetProvenanceBundle`) : 33 s → 2 s sur Fabric.
- La latence restante vient du temps de bloc du `test-network` (BatchTimeout 2 s)
  et de l'attente du commit : sur une vraie fédération (rounds de plusieurs minutes),
  quelques secondes par round restent négligeables ; sur nos rounds simulés de < 1 s,
  elles ne le sont pas. À déclarer dans le rapport.

## D10 — Processus distincts et panne réelle
- `federated_learning/distributed.py` : 1 serveur Flower + 3 cliniques, chacune
  dans son propre processus, qui ne charge que sa partition et ne transmet que
  ses poids (gRPC). Dans ce mode, le modèle global est ancré dans
  `aggregate_evaluate`, quand les cliniques l'ont évalué : ses métriques sont
  celles du modèle publié, et il est ancré avant d'être redistribué.
- `blockchain/fabric/outage_demo.py` : arrêt réel de l'orderer Fabric
  (`docker stop`) après le round 1 ; les ancrages du round 2 partent en file,
  sont rejoués après `docker start`, et la provenance reste complète
  (`docs/resultats/panne_fabric.md`).
