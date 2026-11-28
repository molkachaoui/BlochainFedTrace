'use strict';

// Tests unitaires du chaincode avec un faux contexte Fabric (pas de réseau).
// Lancer : npm test (dans blockchain/contracts/fedtrace)

const test = require('node:test');
const assert = require('node:assert');
const FedTraceContract = require('../lib/fedtrace');

function makeCtx(msp = 'Org1MSP') {
    const state = new Map();
    const history = new Map();
    let n = 0;
    const ctx = {
        msp,
        clientIdentity: { getMSPID: () => ctx.msp },
        stub: {
            getState: async (k) => state.get(k) || Buffer.alloc(0),
            putState: async (k, v) => {
                state.set(k, v);
                const h = history.get(k) || [];
                h.push({ txId: `tx${n}`, value: v, isDelete: false, timestamp: { seconds: 1700000000 + n, nanos: 0 } });
                history.set(k, h);
            },
            getTxID: () => `tx${++n}`,
            getTxTimestamp: () => ({ seconds: 1700000000 + n, nanos: 0 }),
            setEvent: () => {},
            getHistoryForKey: async (k) => {
                const items = [...(history.get(k) || [])];
                return {
                    next: async () => (items.length ? { value: items.shift(), done: false } : { done: true }),
                    close: async () => {},
                };
            },
        },
    };
    return ctx;
}

const model = (h, parent, r) => JSON.stringify({
    round_id: r, model_hash: h, parent_model_hash: parent, strategy: 'median',
    accepted: [], rejected: [], metrics: {},
});

test('modèle ancré puis vérifiable, doublon refusé', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx();
    const receipt = JSON.parse(await cc.RegisterGlobalModel(ctx, model('m0', null, 0)));
    assert.strictEqual(receipt.record_key, 'm0');
    assert.strictEqual(await cc.ModelExists(ctx, 'm0'), true);
    assert.strictEqual(await cc.ModelExists(ctx, 'mX'), false);
    await assert.rejects(cc.RegisterGlobalModel(ctx, model('m0', null, 0)), /DUPLICATE/);
});

test('parent non ancré refusé et provenance jusqu\'au round 0', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx();
    await assert.rejects(cc.RegisterGlobalModel(ctx, model('m1', 'absent', 1)), /INVALID/);
    await cc.RegisterGlobalModel(ctx, model('m0', null, 0));
    await cc.RegisterGlobalModel(ctx, model('m1', 'm0', 1));
    await cc.RegisterGlobalModel(ctx, model('m2', 'm1', 2));
    const chain = JSON.parse(await cc.GetModelProvenance(ctx, 'm2'));
    assert.deepStrictEqual(chain.map((m) => m.model_hash), ['m2', 'm1', 'm0']);
});

test('une clinique ne peut ancrer que ses propres contributions', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx('Org1MSP');
    const rec = (clinic, h) => JSON.stringify({ round_id: 1, clinic_id: clinic, update_hash: h, num_samples: 10 });
    await cc.RegisterContribution(ctx, rec('clinic_A', 'u1'));
    await assert.rejects(cc.RegisterContribution(ctx, rec('clinic_B', 'u2')), /FORBIDDEN/);
    ctx.msp = 'Org2MSP';
    await cc.RegisterContribution(ctx, rec('clinic_B', 'u2'));
    const block = JSON.parse(await cc.ReadRecord(ctx, 'contribution', 'u2'));
    assert.strictEqual(block.submitter_msp, 'Org2MSP');
});

const diag = (id, m, clinic = 'clinic_A', extra = {}) => JSON.stringify({
    diagnosis_id: id, model_hash: m, explanation_hash: 'e1', clinic_id: clinic,
    case_pseudonym: 'CASE-1', probability: 0.9, validation_status: 'certified', ...extra,
});

test('diagnostic lisible et historique d\'une clé', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx();
    await cc.RegisterGlobalModel(ctx, model('m0', null, 0));
    await cc.RegisterDiagnosis(ctx, diag('d1', 'm0'));
    assert.strictEqual(JSON.parse(await cc.ReadRecord(ctx, 'diagnosis', 'd1')).payload.probability, 0.9);
    assert.strictEqual(await cc.ReadRecord(ctx, 'diagnosis', 'absent'), '');
    const hist = JSON.parse(await cc.GetHistory(ctx, 'd1'));
    assert.strictEqual(hist.length, 1);
    assert.strictEqual(hist[0].kind, 'diagnosis');
});

test('arbre de provenance en un seul appel', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx('Org1MSP');
    await cc.RegisterGlobalModel(ctx, model('m0', null, 0));
    await cc.RegisterContribution(ctx, JSON.stringify({ round_id: 1, clinic_id: 'clinic_A', update_hash: 'uA', num_samples: 5 }));
    const m1 = JSON.parse(model('m1', 'm0', 1));
    m1.accepted = ['uA'];
    m1.rejected = ['uX'];
    await cc.RegisterGlobalModel(ctx, JSON.stringify(m1));
    await cc.RegisterDiagnosis(ctx, diag('d1', 'm1'));
    const b = JSON.parse(await cc.GetProvenanceBundle(ctx, '', 'd1'));
    assert.strictEqual(b.diagnosis.payload.model_hash, 'm1');
    assert.deepStrictEqual(b.models.map((m) => m.key), ['m1', 'm0']);
    assert.strictEqual(b.contributions.uA.submitter_msp, 'Org1MSP');
    assert.strictEqual(b.contributions.uX, null);
});

test('seul le serveur d\'agrégation ancre un modèle global', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx('Org2MSP');
    await assert.rejects(cc.RegisterGlobalModel(ctx, model('m0', null, 0)), /FORBIDDEN/);
    ctx.msp = 'Org1MSP';
    await cc.RegisterGlobalModel(ctx, model('m0', null, 0));
});

test('diagnostic : modèle non certifié, mauvaise clinique, doublon', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx('Org1MSP');
    await assert.rejects(cc.RegisterDiagnosis(ctx, diag('d1', 'inconnu')), /INVALID: modèle non certifié/);
    await cc.RegisterGlobalModel(ctx, model('m0', null, 0));
    await assert.rejects(cc.RegisterDiagnosis(ctx, diag('d1', 'm0', 'clinic_B')), /FORBIDDEN/);
    await cc.RegisterDiagnosis(ctx, diag('d1', 'm0'));
    await assert.rejects(cc.RegisterDiagnosis(ctx, diag('d1', 'm0')), /DUPLICATE/);
    await assert.rejects(cc.RegisterDiagnosis(ctx, diag('d2', 'm0', 'clinic_A', { probability: 1.5 })), /INVALID/);
});

test('données manquantes, JSON invalide, champs interdits et poids complets refusés', async () => {
    const cc = new FedTraceContract();
    const ctx = makeCtx('Org1MSP');
    const contrib = (extra) => JSON.stringify({ round_id: 1, clinic_id: 'clinic_A', update_hash: 'u', num_samples: 5, ...extra });
    await assert.rejects(cc.RegisterContribution(ctx, '{pas du json'), /INVALID: JSON illisible/);
    await assert.rejects(cc.RegisterContribution(ctx, contrib({ update_hash: undefined })), /INVALID: champ manquant update_hash/);
    await assert.rejects(cc.RegisterContribution(ctx, contrib({ round_id: '1' })), /INVALID: round_id/);
    await assert.rejects(cc.RegisterContribution(ctx, contrib({ patient_name: 'Dupont' })), /INVALID: champ non autorisé patient_name/);
    await assert.rejects(cc.RegisterContribution(ctx, contrib({ clinic_id: 'clinic_Z' })), /INVALID: clinique inconnue/);
    const heavy = JSON.parse(model('m0', null, 0));
    heavy.metrics = { weights: Array.from({ length: 931 }, () => Math.random()) };
    await assert.rejects(cc.RegisterGlobalModel(ctx, JSON.stringify(heavy)), /trop volumineux/);
});
