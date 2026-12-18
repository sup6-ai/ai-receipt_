import test from 'node:test';
import assert from 'node:assert/strict';
import {savingsSummary} from '../src/savings.js';
test('unpriced opportunities display tokens rather than a fake zero',()=>{
 const v=savingsSummary({currency:'USD',open_reviews:1,available_input_tokens:120,available_savings:null});
 assert.equal(v.available.value,'120 tokens'); assert.equal(v.available.unit,'Cost unavailable');
 assert.equal(v.acceptedEstimate.value,'No accepted reviews');
});
test('known tiny prices, zero and negative estimates stay distinguishable',()=>{
 const v=savingsSummary({currency:'USD',open_reviews:1,available_savings:0.00001,estimated_savings:-0.04,accepted_reviews:1});
 assert.equal(v.available.value,'<$0.01'); assert.equal(v.acceptedEstimate.value,'$0.04 extra');
 assert.equal(savingsSummary({currency:'USD',available_savings:0}).available.value,'$0.00');
});
test('missing FX with a priced comparison shows token estimate and explains missing money',()=>{
 const v=savingsSummary({currency:'INR',accepted_reviews:1,priced_reviews:1,accepted_input_tokens:10});
 assert.equal(v.acceptedEstimate.value,'10 tokens'); assert.equal(v.acceptedEstimate.unit,'Exchange rate unavailable');
});
