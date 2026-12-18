import test from 'node:test';
import assert from 'node:assert/strict';
import {formatMoney} from '../src/currency.js';
import {receiptCSV} from '../src/reporting.js';
test('money formatting does not convert',()=>{assert.equal(formatMoney(20,'INR'),'₹20.00');assert.equal(formatMoney(20,'USD'),'$20.00');assert.equal(formatMoney(null,'INR'),'Unknown')});
test('receipt exports selected currency and converted cost',()=>{const csv=receiptCSV({currency:'INR',fx:{rate:92.51,date:'2026-12-10'},summary:{estimated_cost:46.255,estimated_usd:.5},models:[],departments:[]},{scope:'organisation',name:'Test',organisation:'Test'});assert.match(csv,/"Currency","INR"/);assert.match(csv,/"46.255"/);assert.doesNotMatch(csv,/"estimated_usd"/)});
