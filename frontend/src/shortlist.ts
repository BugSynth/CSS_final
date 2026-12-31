import { verified, type Decision, type Session, type Shop } from "./session.ts";

export const limit=6;
export type Picked={shop:Shop; row:Decision; pending:boolean};

// Only retain identifiers. All displayed facts come from this verified run.
export function availablePicks(view:Session) {
  const result=new Map<string,Picked>();
  const rec=verified(view);
  if(!rec) return result;
  const shops=new Map(view.insights?.candidates.map(shop=>[shop.business_id,shop]));
  for(const bucket of ["ranking","pending"] as const) {
    for(const row of rec[bucket]) {
      const shop=shops.get(row.business_id);
      if(shop) result.set(row.business_id,{row,shop,pending:bucket==="pending"});
    }
  }
  return result;
}

export function restorePicks(raw:string|null, available:Map<string,Picked>):string[] {
  try {
    const ids=JSON.parse(raw??"[]");
    if(Array.isArray(ids)) return [...new Set<string>(ids.filter(id=>available.has(id)))].slice(0,limit);
  } catch { /* Discard malformed tab data. */ }
  return [];
}
