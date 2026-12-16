/*
 * File: frontend/tests/mentor-ui.test.js
 * What this file does in our project:
 *   Regression test suite covering key UI calculation, formatting, and insight rules
 *   validated during mentor/reviewer checks.
 * What it is responsible for:
 *   1. Verifying sub-cent monetary values remain visibly non-zero (<$0.01 / <₹0.01).
 *   2. Verifying automatic unit scaling for carbon emissions (mg/g/kg CO₂e) and energy (Wh/kWh).
 *   3. Verifying usageHeadline(), isManualMatch(), and highestEmissionDay() edge cases.
 */

// Import Node's built-in test runner.
import test from 'node:test';
// Import strict assertions to validate exact strings, booleans, and nulls.
import assert from 'node:assert/strict';
// Import formatting utilities from currency.js.
import {formatMoney,formatQuantity} from '../src/currency.js';
// Import analytical insight helpers from insights.js.
import {modelShare,usageHeadline,isManualMatch,highestEmissionDay} from '../src/insights.js';

// Verify money rounding preserves visibility of tiny positive/negative non-zero costs.
test('currency is rounded, nonzero small amounts remain distinguishable',()=>{
 // Tiny positive INR cost below 1 paisa renders as "<₹0.01" instead of ₹0.00.
 assert.equal(formatMoney(0.000000045,'INR'),'<₹0.01');
 // Normal amounts round to two decimal places.
 assert.equal(formatMoney(1.23456,'INR'),'₹1.23');
 // Exact zero renders cleanly as ₹0.00.
 assert.equal(formatMoney(0,'INR'),'₹0.00');
 // Missing amounts render as "Unknown".
 assert.equal(formatMoney(null,'INR'),'Unknown');
 // Tiny positive USD cost below 1 cent renders as "<$0.01".
 assert.equal(formatMoney(.000003,'USD'),'<$0.01');
 // Tiny negative USD adjustment preserves the Unicode minus sign before "<$0.01".
 assert.equal(formatMoney(-.000003,'USD'),'−<$0.01');
});

// Verify quantity formatter scales metric prefixes cleanly while preserving "Unknown" for nulls.
test('quantities use readable units without changing values',()=>{
 // Small gram values (<0.01 g) scale to milligrams with unit preserved ("2 mg CO₂e").
 assert.equal(formatQuantity(.002,'g CO₂e'),'2 mg CO₂e');
 // Extremely small gram values (<0.01 mg after scaling) show "<0.01 mg".
 assert.equal(formatQuantity(.000000045,'g'),'<0.01 mg');
 // Large gram values (>=1000 g) scale to kilograms ("1.23 kg").
 assert.equal(formatQuantity(1234,'g'),'1.23 kg');
 // Small kWh electricity figures (<0.01 kWh) scale to watt-hours ("1 Wh").
 assert.equal(formatQuantity(.001,'kWh'),'1 Wh');
 // Missing quantities render as "Unknown" without appending the unit.
 assert.equal(formatQuantity(null,'kWh'),'Unknown');
});

// Verify usageHeadline() computes shares from complete backend model totals and handles missing data.
test('headline is calculated from complete backend model totals, handles missing data',()=>{
 // Construct a mock backend response with two models where model A dominates cost and emissions.
 const data={models:[{model:'model A',estimated_cost:8.62,co2_g:94},{model:'model B',estimated_cost:1.38,co2_g:6}],summary:{calls:20}};
 // Expect headline to state both cost share (86.2%) and emissions share (94.0%) for model A.
 assert.equal(usageHeadline(data),'model A accounts for 86.2% of known cost and 94.0% of estimated emissions. Review its usage.');
 // When calls exist but pricing is null, expect the pricing-unavailable guidance message.
 assert.equal(usageHeadline({summary:{calls:2},models:[{estimated_cost:null}]}),'Pricing is unavailable. Review model coverage.');
 // When there are zero recorded calls, expect the empty-state message.
 assert.equal(usageHeadline({summary:{calls:0}}),'No recorded usage yet.');
});

// Verify isManualMatch() flags only uncalibrated heuristic/candidate categories for manual review.
test('only uncalibrated candidates are separated, exact matching unchanged',()=>{
 // Loop through candidate/heuristic match kinds that must return true.
 for (const k of ['semantic_candidate','semantic_response_cache','lexical_candidate','lexical_similarity']) assert.equal(isManualMatch(k),true);
 // Loop through calibrated/exact/compression categories that must return false.
 for (const k of ['semantic_similarity','exact_repetition','exact_response_cache','prompt_compression']) assert.equal(isManualMatch(k),false);
});

// Verify highestEmissionDay() dynamically finds the peak positive emission day from trend rows.
test('emission headline detects highest measured estimate, not a hardcoded date',()=>{
 // Sample trend series including a null co2_g day to verify null values are ignored.
 const trend=[{date:'2026-11-10',co2_g:0.01},{date:'2026-11-20',co2_g:2},{date:'2026-11-21',co2_g:null}];
 // Expect 2026-11-20 (co2_g: 2) to be selected as the peak day.
 assert.equal(highestEmissionDay(trend).date,'2026-11-20');
 // Empty trend array should safely return null.
 assert.equal(highestEmissionDay([]),null);
 // Empty model array in modelShare() should safely return null.
 assert.equal(modelShare([], 'co2_g'),null);
});
