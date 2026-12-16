import { formatMoney, formatQuantity } from "./currency.js";
export async function api(path, opts={}) {
  const token=sessionStorage.getItem('receipt_token');
  const response=await fetch(path,{...opts,headers:{...(opts.body?{'Content-Type':'application/json'}:{}),...(token?{Authorization:`Bearer ${token}`}:{ }),...opts.headers}});
  if(!response.ok){let msg;try{const data=await response.json();msg=typeof data.detail==='string'?data.detail:JSON.stringify(data.detail)}catch{msg=await response.text()}const e=new Error(msg||`HTTP ${response.status}`);e.status=response.status;throw e}
  return response.json();
}
export const keys=['org','dept','team','member','project'];
export const labels={org:'Organisation',dept:'Department',team:'Team',member:'Member',project:'Project'};
export const formatNumber=v=>v==null?'—':formatQuantity(v);
export const formatUsd=v=>v==null?'—':formatMoney(v,'USD');
