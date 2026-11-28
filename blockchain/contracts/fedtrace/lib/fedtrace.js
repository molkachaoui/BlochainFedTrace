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
 *  - un modèle global ne peut être ancré que par l'organisation du serveur
 *    d'agrégation (AGGREGATOR_MSP ; Org1MSP dans le prototype) ;
 *  - un diagnostic est soumis par l'organisation de la clinique émettrice et
 *    doit citer un modèle déjà ancré (certifié) ;
 *  - champs obligatoires et types vérifiés ; champs inconnus refusés et taille
 *    bornée (MAX_RECORD_BYTES) : ni données patient ni poids complets ;
 *  - aucune horloge locale : l'horodatage vient de la transaction, pour que
 *    tous les pairs qui endossent calculent le même résultat.
 */

const { Contract } = require('fabric-contract-api');

const CLINIC_MSP = {
    clinic_A: 'Org1MSP',
    clinic_B: 'Org2MSP',
    clinic_C: 'Org3MSP',
};
const AGGREGATOR_MSP = 'Org1MSP';
const KINDS = ['contribution', 'model', 'diagnosis'];
const MAX_RECORD_BYTES = 8192; // un modèle complet (931 poids) dépasse largement cette taille

// Champs autorisés : [nom, type attendu, obligatoire]
const SCHEMAS = {
    contribution: [
        ['round_id', 'integer', true], ['clinic_id', 'string', true], ['update_hash', 'string', true],
        ['num_samples', 'integer', true], ['privacy_params', 'object', false],
        ['update_ref', 'string', false], ['timestamp', 'string', false],
    ],
    model: [
        ['round_id', 'integer', true], ['model_hash', 'string', true],
        ['parent_model_hash', 'string', false], ['strategy', 'string', true],
        ['accepted', 'array', true], ['rejected', 'array', true], ['metrics', 'object', true],
        ['model_ref', 'string', false], ['timestamp', 'string', false],
    ],
    diagnosis: [
        ['diagnosis_id', 'string', true], ['model_hash', 'string', true],
        ['explanation_hash', 'string', true], ['clinic_id', 'string', true],
        ['case_pseudonym', 'string', true], ['probability', 'number', true],
        ['validation_status', 'string', false], ['timestamp', 'string', false],
    ],
};

function typeOk(value, type) {
    if (type === 'integer') return Number.isInteger(value);
    if (type === 'array') return Array.isArray(value);
    if (type === 'object') return value !== null && typeof value === 'object' && !Array.isArray(value);
    return typeof value === type;
}

function parseRecord(kind, recordJson) {
    if (Buffer.byteLength(recordJson || '', 'utf8') > MAX_RECORD_BYTES) {
        throw new Error(`INVALID: enregistrement trop volumineux (> ${MAX_RECORD_BYTES} octets)`);
    }
    let rec;
    try {
        rec = JSON.parse(recordJson);
    } catch (e) {
        throw new Error('INVALID: JSON illisible');
    }
    if (!rec || typeof rec !== 'object' || Array.isArray(rec)) {
        throw new Error('INVALID: objet JSON attendu');
    }
    const fields = SCHEMAS[kind];
    const allowed = new Set(fields.map(([name]) => name));
    for (const name of Object.keys(rec)) {
        if (!allowed.has(name)) throw new Error(`INVALID: champ non autorisé ${name}`);
    }
    for (const [name, type, required] of fields) {
        const value = rec[name];
        if (value === undefined || value === null) {
            if (required) throw new Error(`INVALID: champ manquant ${name}`);
            continue;
        }
        if (!typeOk(value, type)) throw new Error(`INVALID: ${name} doit être de type ${type}`);
    }
    if (kind === 'diagnosis' && (rec.probability < 0 || rec.probability > 1)) {
        throw new Error('INVALID: probability hors de [0, 1]');
    }
    if (kind === 'contribution' && rec.num_samples <= 0) {
        throw new Error('INVALID: num_samples doit être positif');
    }
    return rec;
}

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
        const rec = parseRecord('contribution', recordJson);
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
        const rec = parseRecord('model', recordJson);
        const msp = ctx.clientIdentity.getMSPID();
        if (msp !== AGGREGATOR_MSP) {
            throw new Error(`FORBIDDEN: ${msp} n'est pas le serveur d'agrégation (${AGGREGATOR_MSP})`);
        }
        if (rec.parent_model_hash && !(await this._exists(ctx, stateKey('model', rec.parent_model_hash)))) {
            throw new Error(`INVALID: modèle parent non ancré ${rec.parent_model_hash}`);
        }
        return this._put(ctx, 'model', rec.model_hash, rec);
    }

    async RegisterDiagnosis(ctx, recordJson) {
        const rec = parseRecord('diagnosis', recordJson);
        const expected = CLINIC_MSP[rec.clinic_id];
        if (!expected) {
            throw new Error(`INVALID: clinique inconnue ${rec.clinic_id}`);
        }
        const msp = ctx.clientIdentity.getMSPID();
        if (msp !== expected) {
            throw new Error(`FORBIDDEN: ${msp} ne peut pas émettre un diagnostic pour ${rec.clinic_id}`);
        }
        if (!(await this._exists(ctx, stateKey('model', rec.model_hash)))) {
            throw new Error(`INVALID: modèle non certifié ${rec.model_hash}`);
        }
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

    /**
     * Arbre de provenance complet en UN appel : diagnostic (facultatif) ->
     * modèles jusqu'au round 0 -> blocs des contributions retenues / écartées.
     * Évite une requête réseau par nœud (la provenance passait de ~33 s à 1 appel).
     */
    async GetProvenanceBundle(ctx, modelHash, diagnosisId) {
        const out = { diagnosis: null, models: [], contributions: {} };
        if (diagnosisId) {
            out.diagnosis = await this._get(ctx, 'diagnosis', diagnosisId);
            if (!out.diagnosis) return JSON.stringify(out);
            modelHash = out.diagnosis.payload.model_hash;
        }
        const seen = new Set();
        let current = modelHash;
        while (current && !seen.has(current)) {
            seen.add(current);
            const block = await this._get(ctx, 'model', current);
            if (!block) break;
            out.models.push(block);
            for (const h of [...(block.payload.accepted || []), ...(block.payload.rejected || [])]) {
                if (!(h in out.contributions)) {
                    out.contributions[h] = await this._get(ctx, 'contribution', h);
                }
            }
            current = block.payload.parent_model_hash;
        }
        return JSON.stringify(out);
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
