import { formatMoney, formatQuantity } from "./currency.js";
export async function api(path, opts={}) {
  const token=sessionStorage.getItem('receipt_token');
  const response=await fetch(path,{...opts,headers:{...(opts.body?{'Content-Type':'application/json'}:{}),...(token?{Authorization:`Bearer ${token}`}:{ }),...opts.headers}});
  if (!response.ok) {
    const body = await response.text();
    let message;
    try {
      const { detail } = JSON.parse(body);
      message = typeof detail === 'string' ? detail : JSON.stringify(detail);
    } catch {
      message = body.startsWith('<') ? '' : body.slice(0, 300);
    }
    const error = new Error(message || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}
export const keys=['org','dept','team','member','project'];
export const labels={org:'Organisation',dept:'Department',team:'Team',member:'Member',project:'Project'};
export const formatNumber=v=>v==null?'—':formatQuantity(v);
export const formatUsd=v=>v==null?'—':formatMoney(v,'USD');
