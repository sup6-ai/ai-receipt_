import test from 'node:test';
import assert from 'node:assert/strict';
import {formatMoney,formatQuantity} from '../src/currency.js';
import {modelShare,usageHeadline,isManualMatch,highestEmissionDay} from '../src/insights.js';
test('currency is rounded, nonzero small amounts remain distinguishable',()=>{
 assert.equal(formatMoney(0.000000045,'INR'),'<₹0.01');
 assert.equal(formatMoney(1.23456,'INR'),'₹1.23');
 assert.equal(formatMoney(0,'INR'),'₹0.00');
 assert.equal(formatMoney(null,'INR'),'Unknown');
 assert.equal(formatMoney(.000003,'USD'),'<$0.01');
 assert.equal(formatMoney(-.000003,'USD'),'−<$0.01');
});
test('quantities use readable units without changing values',()=>{
 assert.equal(formatQuantity(.002,'g CO₂e'),'2 mg CO₂e');
 assert.equal(formatQuantity(.000000045,'g'),'<0.01 mg');
 assert.equal(formatQuantity(1234,'g'),'1.23 kg');
 assert.equal(formatQuantity(.001,'kWh'),'1 Wh');
 assert.equal(formatQuantity(null,'kWh'),'Unknown');
});
test('headline is calculated from complete backend model totals, handles missing data',()=>{
 const data={models:[{model:'model A',estimated_cost:8.62,co2_g:94},{model:'model B',estimated_cost:1.38,co2_g:6}],summary:{calls:20}};
 assert.equal(usageHeadline(data),'model A accounts for 86.2% of known cost and 94.0% of estimated emissions. Review its usage.');
 assert.equal(usageHeadline({summary:{calls:2},models:[{estimated_cost:null}]}),'Pricing is unavailable. Review model coverage.');
 assert.equal(usageHeadline({summary:{calls:0}}),'No recorded usage yet.');
});
test('only uncalibrated candidates are separated, exact matching unchanged',()=>{
 for (const k of ['semantic_candidate','semantic_response_cache','lexical_candidate','lexical_similarity']) assert.equal(isManualMatch(k),true);
 for (const k of ['semantic_similarity','exact_repetition','exact_response_cache','prompt_compression']) assert.equal(isManualMatch(k),false);
});
test('emission headline detects highest measured estimate, not a hardcoded date',()=>{
 const trend=[{date:'2026-11-10',co2_g:0.01},{date:'2026-11-20',co2_g:2},{date:'2026-11-21',co2_g:null}];
 assert.equal(highestEmissionDay(trend).date,'2026-11-20');
 assert.equal(highestEmissionDay([]),null);
 assert.equal(modelShare([], 'co2_g'),null);
});
