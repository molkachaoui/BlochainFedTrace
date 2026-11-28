#!/usr/bin/env bash
# Réseau Hyperledger Fabric de FedTrace (à lancer dans WSL Ubuntu).
#
#   ./fedtrace_network.sh up       réseau 3 cliniques + canal fedtrace + chaincode
#   ./fedtrace_network.sh deploy   (re)déploie seulement le chaincode (CC_SEQUENCE=n)
#   ./fedtrace_network.sh down     arrête et efface tout le réseau
#
# Organisations : Org1 = clinic_A, Org2 = clinic_B, Org3 = clinic_C, un orderer Raft.
# Politique d'endossement : celle du canal (MAJORITY), soit 2 cliniques sur 3.
#
# Variables : FABRIC_SAMPLES (défaut ~/fabric/fabric-samples),
#             CC_VERSION (1.0), CC_SEQUENCE (1).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CC_SRC="$(cd "$HERE/../contracts/fedtrace" && pwd)"
FABRIC_SAMPLES="${FABRIC_SAMPLES:-$HOME/fabric/fabric-samples}"
NETWORK="$FABRIC_SAMPLES/test-network"
CHANNEL_NAME=fedtrace
CC_NAME=fedtrace
CC_VERSION="${CC_VERSION:-1.0}"
CC_SEQUENCE="${CC_SEQUENCE:-1}"

export PATH="$FABRIC_SAMPLES/bin:$PATH"
export FABRIC_CFG_PATH="$FABRIC_SAMPLES/config/"

deploy() {
  cd "$NETWORK"
  # Les scripts de test-network attendent ces variables globales.
  export TEST_NETWORK_HOME="$NETWORK" VERBOSE=false
  INIT_REQUIRED="" CC_END_POLICY="" CC_COLL_CONFIG="" DELAY=3 MAX_RETRY=5
  # Les scripts de test-network utilisent des variables non définies et des
  # « grep » qui peuvent échouer : ils gèrent eux-mêmes les erreurs.
  set +eu
  . scripts/utils.sh
  . scripts/envVar.sh
  . scripts/ccutils.sh

  # Copie sans node_modules : les pairs font eux-mêmes « npm install ».
  local build; build="$(mktemp -d)"
  cp "$CC_SRC/package.json" "$CC_SRC/index.js" "$build/"
  cp -r "$CC_SRC/lib" "$build/"
  peer lifecycle chaincode package "${CC_NAME}.tar.gz" --path "$build" \
    --lang node --label "${CC_NAME}_${CC_VERSION}"
  rm -rf "$build"
  PACKAGE_ID=$(peer lifecycle chaincode calculatepackageid "${CC_NAME}.tar.gz")

  for org in 1 2 3; do installChaincode $org; done
  for org in 1 2 3; do approveForMyOrg $org; done
  checkCommitReadiness 1 '"Org1MSP": true' '"Org2MSP": true' '"Org3MSP": true'
  commitChaincodeDefinition 1 2 3
  queryCommitted 1
  echo "Chaincode ${CC_NAME} v${CC_VERSION} (séquence ${CC_SEQUENCE}) déployé sur ${CHANNEL_NAME}."
}

case "${1:-}" in
  up)
    cd "$NETWORK"
    ./network.sh down
    ./network.sh up createChannel -c "$CHANNEL_NAME"
    (cd addOrg3 && ./addOrg3.sh up -c "$CHANNEL_NAME")
    deploy
    ;;
  deploy)
    deploy
    ;;
  down)
    cd "$NETWORK"
    ./network.sh down
    ;;
  *)
    echo "usage : $0 up | deploy | down" >&2
    exit 1
    ;;
esac
