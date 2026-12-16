/*
 * File: frontend/src/api.js
 * What this file does in our project:
 *   Acts as the shared HTTP client and domain metadata helper for the frontend.
 * What it is responsible for:
 *   1. Sending authenticated fetch requests to backend API endpoints with bearer tokens.
 *   2. Normalizing backend error responses into readable JavaScript Error objects.
 *   3. Exporting standard hierarchy scope keys/labels and null-safe number/USD formatters.
 */

// Import our display-only currency and quantity formatters so null-safe wrappers can reuse them.
import { formatMoney, formatQuantity } from "./currency.js";

// Send an authenticated JSON request to the backend API and return the parsed JSON response.
export async function api(path, opts={}) {
  // Read the current session bearer token from sessionStorage (scoped per browser tab session).
  const token=sessionStorage.getItem('receipt_token');
  // Execute the HTTP request, automatically attaching JSON Content-Type (when a body exists) and Bearer auth headers.
  const response=await fetch(path,{
    // Spread any caller-supplied fetch options such as method, body, or signal.
    ...opts,
    // Build the combined headers object without overwriting caller-provided custom headers.
    headers:{
      // Only add Content-Type: application/json when a request payload body is actually being sent.
      ...(opts.body?{'Content-Type':'application/json'}:{}),
      // Attach the Authorization header only if a session token is currently stored.
      ...(token?{Authorization:`Bearer ${token}`}:{ }),
      // Allow explicit headers passed in opts to override defaults if needed.
      ...opts.headers
    }
  });
  // Handle non-2xx HTTP status codes by extracting the backend's error message before throwing.
  if(!response.ok){
    // Hold the extracted error text to attach to the thrown Error object.
    let msg;
    // Try parsing the error body as JSON first (FastAPI typically returns { detail: ... }).
    try{
      // Parse the JSON error payload from the response body.
      const data=await response.json();
      // Use data.detail directly if it is a string, otherwise stringify structured validation details.
      msg=typeof data.detail==='string'?data.detail:JSON.stringify(data.detail)
    }catch{
      // Fall back to reading raw text if the backend response is not valid JSON.
      msg=await response.text()
    }
    // Create an Error instance with the parsed message or a generic HTTP status fallback.
    const e=new Error(msg||`HTTP ${response.status}`);
    // Attach the HTTP status code so callers can inspect 401/403/404 status handling if required.
    e.status=response.status;
    // Reject the promise with our enriched Error object.
    throw e
  }
  // Parse and return the JSON payload for successful HTTP responses.
  return response.json();
}

// Ordered list of organisational hierarchy keys used across filters, tabs, and breakdowns.
export const keys=['org','dept','team','member','project'];

// Human-readable display labels corresponding to each scope key in `keys`.
export const labels={org:'Organisation',dept:'Department',team:'Team',member:'Member',project:'Project'};

// Format a numeric count/quantity safely, displaying an em-dash ('—') when the value is null or undefined.
export const formatNumber=v=>v==null?'—':formatQuantity(v);

// Format a USD dollar figure safely, displaying an em-dash ('—') when the value is null or undefined.
export const formatUsd=v=>v==null?'—':formatMoney(v,'USD');
