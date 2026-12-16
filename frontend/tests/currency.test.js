/*
 * File: frontend/tests/currency.test.js
 * What this file does in our project:
 *   Unit test suite verifying currency formatting and CSV export currency integrity.
 * What it is responsible for:
 *   1. Ensuring formatMoney() formats INR/USD without performing client-side FX conversion.
 *   2. Verifying receiptCSV() exports the selected currency and backend-converted cost
 *      without leaking raw internal USD fields when INR is active.
 */

// Import Node's built-in test runner so tests run cleanly with `node --test` and zero external test deps.
import test from 'node:test';
// Import Node's strict assertion library for exact equality and regex matching checks.
import assert from 'node:assert/strict';
// Import the currency formatting helper under test.
import {formatMoney} from '../src/currency.js';
// Import the CSV report generator under test.
import {receiptCSV} from '../src/reporting.js';

// Test case 1: Verify display-only money formatting never alters numeric amounts across currencies.
test('money formatting does not convert',()=>{
  // Formatting 20 as INR should render ₹20.00 directly without applying an exchange rate.
  assert.equal(formatMoney(20,'INR'),'₹20.00');
  // Formatting 20 as USD should render $20.00 directly.
  assert.equal(formatMoney(20,'USD'),'$20.00');
  // Null amounts must fall back to "Unknown" rather than showing ₹0.00.
  assert.equal(formatMoney(null,'INR'),'Unknown')
});

// Test case 2: Verify exported CSV reports include the selected currency and backend-converted estimated_cost.
test('receipt exports selected currency and converted cost',()=>{
  // Build a sample CSV export using an INR payload with both estimated_cost and raw estimated_usd present.
  const csv=receiptCSV(
    {currency:'INR',fx:{rate:92.51,date:'2026-12-10'},summary:{estimated_cost:46.255,estimated_usd:.5},models:[],departments:[]},
    {scope:'organisation',name:'Test',organisation:'Test'}
  );
  // Confirm the Currency metadata row reflects INR.
  assert.match(csv,/"Currency","INR"/);
  // Confirm the exported total row contains the backend-converted INR cost (46.255).
  assert.match(csv,/"46.255"/);
  // Confirm the internal estimated_usd column header is not emitted in the standardised CSV schema.
  assert.doesNotMatch(csv,/"estimated_usd"/)
});
