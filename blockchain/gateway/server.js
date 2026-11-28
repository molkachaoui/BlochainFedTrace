'use strict';

/**
 * Passerelle REST locale FedTrace -> Hyperledger Fabric.
 *
 * Fabric n'a pas de SDK Python maintenu : BlockchainService (Python) appelle
 * cette petite API HTTP, qui soumet les transactions avec le SDK officiel
 * @hyperledger/fabric-gateway. Elle tourne dans WSL, à côté du réseau.
 *
 * Chaque clinique a sa propre identité (User1 de son organisation) :
 * une contribution est signée par la clinique concernée. Les modèles globaux
 * et diagnostics sont soumis avec l'identité de clinic_A (Org1) par défaut.
 *
 * Variables : FABRIC_TEST_NETWORK (chemin de test-network), GATEWAY_PORT (3000),
 * FABRIC_CHANNEL (fedtrace), FABRIC_CHAINCODE (fedtrace).
 *
 * Routes (JSON) :
 *   GET  /health
 *   POST /contribution   POST /model   POST /diagnosis   -> {tx_id, record_key}
 *   GET  /model/<hash>/exists -> {exists}
 *   GET  /diagnosis/<id>      -> bloc ancré ou 404
 *   GET  /provenance/<hash>   -> [GlobalModelRecord...]
 *   GET  /history/<key>       -> [{kind, key, tx_id, timestamp, block}...]
 *   GET  /bundle/<hash>[?diagnosis=<id>] -> {diagnosis, models, contributions} (provenance en 1 appel)
 * Erreurs : 409 doublon, 403 interdit, 400 invalide, 503 réseau indisponible.
 */

const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const grpc = require('@grpc/grpc-js');
const { connect, hash, signers } = require('@hyperledger/fabric-gateway');

const NETWORK = process.env.FABRIC_TEST_NETWORK
    || path.join(process.env.HOME || '', 'fabric', 'fabric-samples', 'test-network');
const PORT = Number(process.env.GATEWAY_PORT || 3000);
const CHANNEL = process.env.FABRIC_CHANNEL || 'fedtrace';
const CHAINCODE = process.env.FABRIC_CHAINCODE || 'fedtrace';

const ORGS = {
    clinic_A: { msp: 'Org1MSP', domain: 'org1.example.com', peer: 'localhost:7051' },
    clinic_B: { msp: 'Org2MSP', domain: 'org2.example.com', peer: 'localhost:9051' },
    clinic_C: { msp: 'Org3MSP', domain: 'org3.example.com', peer: 'localhost:11051' },
};
const DEFAULT_CLINIC = 'clinic_A';

function orgDir(org) {
    return path.join(NETWORK, 'organizations', 'peerOrganizations', org.domain);
}

function firstFile(dir) {
    return path.join(dir, fs.readdirSync(dir)[0]);
}

function newConnection(org) {
    const tlsCert = fs.readFileSync(path.join(orgDir(org), 'peers', `peer0.${org.domain}`, 'tls', 'ca.crt'));
    const client = new grpc.Client(org.peer, grpc.credentials.createSsl(tlsCert), {
        'grpc.ssl_target_name_override': `peer0.${org.domain}`,
    });
    const user = path.join(orgDir(org), 'users', `User1@${org.domain}`, 'msp');
    const credentials = fs.readFileSync(firstFile(path.join(user, 'signcerts')));
    const key = crypto.createPrivateKey(fs.readFileSync(firstFile(path.join(user, 'keystore'))));
    const gateway = connect({
        client,
        identity: { mspId: org.msp, credentials },
        signer: signers.newPrivateKeySigner(key),
        hash: hash.sha256,
        evaluateOptions: () => ({ deadline: Date.now() + 5000 }),
        endorseOptions: () => ({ deadline: Date.now() + 15000 }),
        submitOptions: () => ({ deadline: Date.now() + 5000 }),
        commitStatusOptions: () => ({ deadline: Date.now() + 60000 }),
    });
    return { client, gateway, contract: gateway.getNetwork(CHANNEL).getContract(CHAINCODE) };
}

const connections = {};
function contractFor(clinicId) {
    const id = ORGS[clinicId] ? clinicId : DEFAULT_CLINIC;
    if (!connections[id]) {
        connections[id] = newConnection(ORGS[id]);
    }
    return connections[id].contract;
}

const utf8 = new TextDecoder();
async function submit(clinicId, fn, ...args) {
    return utf8.decode(await contractFor(clinicId).submitTransaction(fn, ...args));
}
async function evaluate(fn, ...args) {
    return utf8.decode(await contractFor(DEFAULT_CLINIC).evaluateTransaction(fn, ...args));
}

function errorStatus(err) {
    const text = `${err.message || ''} ${(err.details || []).map((d) => d.message).join(' ')}`;
    if (text.includes('DUPLICATE')) return [409, text];
    if (text.includes('FORBIDDEN')) return [403, text];
    if (text.includes('INVALID')) return [400, text];
    return [503, text];
}

function readBody(req) {
    return new Promise((resolve, reject) => {
        let data = '';
        req.on('data', (c) => { data += c; });
        req.on('end', () => resolve(data));
        req.on('error', reject);
    });
}

function send(res, status, obj) {
    res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify(obj));
}

async function route(req, res) {
    const parts = decodeURIComponent(new URL(req.url, 'http://x').pathname).split('/').filter(Boolean);
    if (req.method === 'GET' && parts[0] === 'health') {
        return send(res, 200, { status: 'ok', channel: CHANNEL, chaincode: CHAINCODE });
    }
    if (req.method === 'POST' && parts.length === 1) {
        const body = await readBody(req);
        const rec = JSON.parse(body);
        const fn = { contribution: 'RegisterContribution', model: 'RegisterGlobalModel', diagnosis: 'RegisterDiagnosis' }[parts[0]];
        if (!fn) return send(res, 404, { error: 'route inconnue' });
        const clinic = parts[0] === 'contribution' ? rec.clinic_id : (rec.clinic_id || DEFAULT_CLINIC);
        return send(res, 200, JSON.parse(await submit(clinic, fn, body)));
    }
    if (req.method === 'GET' && parts[0] === 'model' && parts[2] === 'exists') {
        return send(res, 200, { exists: (await evaluate('ModelExists', parts[1])) === 'true' });
    }
    if (req.method === 'GET' && parts[0] === 'diagnosis' && parts.length === 2) {
        const out = await evaluate('ReadRecord', 'diagnosis', parts[1]);
        return out ? send(res, 200, JSON.parse(out)) : send(res, 404, { error: 'absent' });
    }
    if (req.method === 'GET' && parts[0] === 'provenance' && parts.length === 2) {
        return send(res, 200, JSON.parse(await evaluate('GetModelProvenance', parts[1])));
    }
    if (req.method === 'GET' && parts[0] === 'bundle') {
        const diagnosis = new URL(req.url, 'http://x').searchParams.get('diagnosis') || '';
        return send(res, 200, JSON.parse(await evaluate('GetProvenanceBundle', parts[1] || '', diagnosis)));
    }
    if (req.method === 'GET' && parts[0] === 'history' && parts.length === 2) {
        return send(res, 200, JSON.parse(await evaluate('GetHistory', parts[1])));
    }
    return send(res, 404, { error: 'route inconnue' });
}

const server = http.createServer((req, res) => {
    route(req, res).catch((err) => {
        const [status, message] = errorStatus(err);
        send(res, status, { error: message.trim() });
    });
});

server.listen(PORT, '0.0.0.0', () => {
    console.log(`Passerelle FedTrace sur http://localhost:${PORT} (canal ${CHANNEL}, chaincode ${CHAINCODE})`);
});

function shutdown() {
    for (const c of Object.values(connections)) {
        c.gateway.close();
        c.client.close();
    }
    server.close(() => process.exit(0));
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
