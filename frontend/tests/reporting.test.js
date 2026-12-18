/*
 * File: frontend/tests/reporting.test.js
 * What this file does in our project:
 *   Unit test suite verifying CSV receipt generation, scope filtering, and CSV cell sanitization.
 * What it is responsible for:
 *   1. Ensuring receiptCSV() exports full backend summary totals rather than bounded history rows.
 *   2. Verifying department-scoped exports omit organisation-wide department breakdowns.
 *   3. Verifying csvCell() escapes quotes, handles nulls, and prevents spreadsheet formula injection.
 */

// Import Node's built-in test runner.
import test from 'node:test';
// Import Node's strict assertion helpers.
import assert from 'node:assert/strict';
// Import the CSV report generator and cell escaping helper under test.
import {receiptCSV,csvCell} from '../src/reporting.js';

// Shared fixture payload containing full summary aggregates, two departments, and a deliberately small history row.
const sample={period:'monthly',start:'2026-12-01T00:00:00Z',end:'2026-12-10T00:00:00Z',carbon_basis:'Estimated',summary:{calls:205,tokens:1000,input_tokens:900,output_tokens:100,co2_g:null,estimated_usd:null},departments:[{dept:'Engineering',calls:200},{dept:'Research',calls:5}],models:[],history:[{calls:1}]};

// Test case 1: Verify organisation CSV uses summary totals (205 calls) rather than summing history ([{calls: 1}]).
test('exports full aggregate and not bounded history',()=>{
  // Generate an organisation-scoped CSV from the sample payload.
  const csv=receiptCSV(sample,{scope:'organisation',name:'Example',organisation:'Example'});
  // Confirm the Total row uses summary.calls (205) and summary.tokens (1000).
  assert.match(csv,/"Total","Example","205","1000"/);
  // Confirm the Engineering department breakdown row is present.
  assert.match(csv,/"Department","Engineering","200"/);
  // Confirm the Research department breakdown row is present.
  assert.match(csv,/"Department","Research","5"/);
  // Confirm the explicit unverified-savings disclaimer row is included.
  assert.match(csv,/"Not verified"/)
});

// Test case 2: Verify department-scoped reports do not include organisation-wide department rows.
test('department report does not emit organisation breakdown',()=>{
  // Export at department scope for Engineering and verify Research does not appear in the CSV.
  assert.doesNotMatch(receiptCSV(sample,{scope:'department',name:'Engineering',organisation:'Example'}),/"Department","Research"/)
});

// Test case 3: Verify csvCell() sanitizes null values, spreadsheet formulas, and embedded double quotes.
test('unknown values and spreadsheet formula injection handled',()=>{
  // Null must serialize to an empty quoted CSV cell ("").
  assert.equal(csvCell(null),'""');
  // Strings starting with '=' must be prefixed with a single quote to neutralize formula execution.
  assert.equal(csvCell('=1+1'),'"\'=1+1"');
  // Internal double quotes must be escaped by doubling them per RFC 4180.
  assert.equal(csvCell('a"b'),'"a""b"')
});
