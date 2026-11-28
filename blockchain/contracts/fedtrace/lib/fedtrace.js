'use strict';

/**
 * Chaincode FedTrace (Hyperledger Fabric).
 *
 * Ancre uniquement des empreintes et des métadonnées (common/schemas.py) :
 * aucune donnée patient, aucun poids de modèle.
 *
 * Clés d'état : "<kind>:<clé>" avec kind = contribution | model | diagnosis.
 * Règles :
 *  - on ajoute, on ne modifie jamais : une clé déjà présente est refusée (DUPLICATE) ;
 *  - une contribution doit être soumise par l'organisation de la clinique
 *    concernée (clinic_A = Org1MSP, clinic_B = Org2MSP, clinic_C = Org3MSP) ;
 *  - aucune horloge locale : l'horodatage vient de la transaction, pour que
 *    tous les pairs qui endossent calculent le même résultat.
 */

const { Contract } = require('fabric-contract-api');

const CLINIC_MSP = {
    clinic_A: 'Org1MSP',
    clinic_B: 'Org2MSP',
    clinic_C: 'Org3MSP',
};
const KINDS = ['contribution', 'model', 'diagnosis'];

function stateKey(kind, key) {
    if (!KINDS.includes(kind)) {
        throw new Error(`INVALID: type inconnu ${kind}`);
    }
    if (!key) {
        throw new Error('INVALID: clé vide');
    }
    return `${kind}:${key}`;
}

function txTime(ctx) {
    const ts = ctx.stub.getTxTimestamp();
    const seconds = typeof ts.seconds === 'object' ? ts.seconds.toNumber() : Number(ts.seconds);
    return new Date(seconds * 1000 + Math.floor(ts.nanos / 1e6)).toISOString();
}

class FedTraceContract extends Contract {
    constructor() {
        super('fedtrace');
    }

    async _exists(ctx, sk) {
        const data = await ctx.stub.getState(sk);
        return !!data && data.length > 0;
    }

    async _put(ctx, kind, key, payload) {
        const sk = stateKey(kind, key);
        if (await this._exists(ctx, sk)) {
            throw new Error(`DUPLICATE: ${kind} déjà ancré : ${key}`);
        }
        const block = {
            kind,
            key,
            payload,
            tx_id: ctx.stub.getTxID(),
            submitter_msp: ctx.clientIdentity.getMSPID(),
            anchored_at: txTime(ctx),
        };
        await ctx.stub.putState(sk, Buffer.from(JSON.stringify(block)));
        ctx.stub.setEvent('Anchored', Buffer.from(JSON.stringify({ kind, key, tx_id: block.tx_id })));
        return JSON.stringify({ tx_id: block.tx_id, record_key: key });
    }

    async _get(ctx, kind, key) {
        const data = await ctx.stub.getState(stateKey(kind, key));
        return data && data.length > 0 ? JSON.parse(data.toString()) : null;
    }

    // ---- écritures ----

    async RegisterContribution(ctx, recordJson) {
        const rec = JSON.parse(recordJson);
        const expected = CLINIC_MSP[rec.clinic_id];
        if (!expected) {
            throw new Error(`INVALID: clinique inconnue ${rec.clinic_id}`);
        }
        const msp = ctx.clientIdentity.getMSPID();
        if (msp !== expected) {
            throw new Error(`FORBIDDEN: ${msp} ne peut pas ancrer pour ${rec.clinic_id}`);
        }
        return this._put(ctx, 'contribution', rec.update_hash, rec);
    }

    async RegisterGlobalModel(ctx, recordJson) {
        const rec = JSON.parse(recordJson);
        if (rec.parent_model_hash && !(await this._exists(ctx, stateKey('model', rec.parent_model_hash)))) {
            throw new Error(`INVALID: modèle parent non ancré ${rec.parent_model_hash}`);
        }
        return this._put(ctx, 'model', rec.model_hash, rec);
    }

    async RegisterDiagnosis(ctx, recordJson) {
        const rec = JSON.parse(recordJson);
        return this._put(ctx, 'diagnosis', rec.diagnosis_id, rec);
    }

    // ---- lectures ----

    async ReadRecord(ctx, kind, key) {
        const block = await this._get(ctx, kind, key);
        return block ? JSON.stringify(block) : '';
    }

    async ModelExists(ctx, modelHash) {
        return this._exists(ctx, stateKey('model', modelHash));
    }

    async GetModelProvenance(ctx, modelHash) {
        const chain = [];
        const seen = new Set();
        let current = modelHash;
        while (current && !seen.has(current)) {
            seen.add(current);
            const block = await this._get(ctx, 'model', current);
            if (!block) {
                break;
            }
            chain.push(block.payload);
            current = block.payload.parent_model_hash;
        }
        return JSON.stringify(chain);
    }

    async GetHistory(ctx, key) {
        const out = [];
        for (const kind of KINDS) {
            const iterator = await ctx.stub.getHistoryForKey(stateKey(kind, key));
            let res = await iterator.next();
            while (!res.done) {
                const m = res.value;
                const seconds = typeof m.timestamp.seconds === 'object'
                    ? m.timestamp.seconds.toNumber() : Number(m.timestamp.seconds);
                out.push({
                    kind,
                    key,
                    tx_id: m.txId,
                    timestamp: new Date(seconds * 1000).toISOString(),
                    is_delete: m.isDelete,
                    block: m.isDelete ? null : JSON.parse(m.value.toString()),
                });
                res = await iterator.next();
            }
            await iterator.close();
        }
        return JSON.stringify(out);
    }
}

module.exports = FedTraceContract;
