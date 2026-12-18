import test from 'node:test';
import assert from 'node:assert/strict';
import {receiptCSV,csvCell} from '../src/reporting.js';
const sample={period:'monthly',start:'2026-12-01T00:00:00Z',end:'2026-12-10T00:00:00Z',carbon_basis:'Estimated',summary:{calls:205,tokens:1000,input_tokens:900,output_tokens:100,co2_g:null,estimated_usd:null},departments:[{dept:'Engineering',calls:200},{dept:'Research',calls:5}],models:[],history:[{calls:1}]};
test('exports full aggregate and not bounded history',()=>{const csv=receiptCSV(sample,{scope:'organisation',name:'Example',organisation:'Example'});assert.match(csv,/"Total","Example","205","1000"/);assert.match(csv,/"Department","Engineering","200"/);assert.match(csv,/"Department","Research","5"/);assert.match(csv,/"Not verified"/)});
test('department report does not emit organisation breakdown',()=>{assert.doesNotMatch(receiptCSV(sample,{scope:'department',name:'Engineering',organisation:'Example'}),/"Department","Research"/)});
test('unknown values and spreadsheet formula injection handled',()=>{assert.equal(csvCell(null),'""');assert.equal(csvCell('=1+1'),'"\'=1+1"');assert.equal(csvCell('a"b'),'"a""b"')});
