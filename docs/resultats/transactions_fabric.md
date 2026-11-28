# Transactions réelles sur Hyperledger Fabric

Démo du 2026-11-28 21:55 : 3 rounds, stratégie median, clinique malveillante clinic_C. Canal `fedtrace`, chaincode `fedtrace`, endossement MAJORITY.

| Type | Round | Clinique | Clé | Statut | Transaction Fabric |
| --- | --- | --- | --- | --- | --- |
| model | 0 |  | `49a2fe48c93a3992…` | anchored | `2a5560e03c78e66c28d2efe7f7be5e5f96cc96a79c5a6aa6e922482c38874c84` |
| contribution | 1 | clinic_A | `2e865a372c056a7c…` | anchored | `640e53d610a3bbea4a666a1bdb19400863af12a8d786416dbf3d5703bdedc361` |
| contribution | 1 | clinic_B | `e604cb17bea9e7c1…` | anchored | `acc0c1ca014a91cf4f4da2fdaba5ce5f246f4f3ba65459c2a310efcfe6bffdce` |
| contribution | 1 | clinic_C | `3f595aaa08c34df9…` | anchored | `87a78f63c81ae36d27b22f50366f2a7c80b04cbb147ffe0c1e867395ba0d18ea` |
| model | 1 |  | `6cbfc0469e539892…` | anchored | `3d652601a1601d6232a09e08a28e39efe45c3d1c93134216cc1a32e23db92fa6` |
| contribution | 2 | clinic_A | `b7f275f0c9304f5d…` | anchored | `ba9ee950388573ea359ba8afcb6b47d84c73070fa6a2d6d7498a7a152bd852ef` |
| contribution | 2 | clinic_B | `073d8a40fbd30b90…` | anchored | `38ebd93a158a0777a7c81b703444b2f463281aca4be1b13a74c9e157c60108d8` |
| contribution | 2 | clinic_C | `a72b460b8ab488a6…` | anchored | `948ce9a9694538f83a571c13c0afe8d264bc8a5a2e2e6af1a96464fdd691586f` |
| model | 2 |  | `5381157f3e26655b…` | anchored | `b16b3342e275ff67d9a5e377f4b6857e53d9e32ad0187004db8eafe91ead0dd5` |
| contribution | 3 | clinic_A | `45004ae1ee29675e…` | anchored | `033c606646026b61edf77c58fe43c93fb46e205db71ab4b76327cb17034b012a` |
| contribution | 3 | clinic_B | `b4e491cae2adbb9b…` | anchored | `2a5b47c918c5f78a088a7492a54b433f71356fe2810cdc86d36ee049b5760695` |
| contribution | 3 | clinic_C | `25a2b72a85e9dc04…` | anchored | `79d695d9105a62dcaef2ab0e8357a54e7831d39418eac86dd945481a549e4087` |
| model | 3 |  | `1cd5388b57cd6735…` | anchored | `6cfec30dfac9776ea825a2825668b865dbde1ecb0c2a8a58755f84f4630c0396` |
| diagnosis | | clinic_B | `D-B2E4251C12` | anchored | `ef14488dc2308868702d08218791ad3f66590b3a50f4b5cab881f7b37a9db41d` |

## Vérifications

- Diagnostic certifié ancré par clinic_B (Org2MSP) : ef14488dc2308868702d08218791ad3f66590b3a50f4b5cab881f7b37a9db41d
- Audit de l'explication : intact
- Modèle falsifié (1 poids) : refusé par la porte de certification
- Diagnostic sur un modèle inconnu, écrit directement : refusé par le chaincode ({"error":"10 ABORTED: failed to endorse transaction, see attached details for more info chaincode response 500, INVALID: modèle non certifié 0000000000000000000000000000000000000000000000000000000000000000"})
- Provenance relue dans Fabric : 4 modèles, 3 cliniques, 33354.46 ms
