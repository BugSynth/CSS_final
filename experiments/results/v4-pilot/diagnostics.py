"""Controls and post-hoc alternative. Do not use the holdout in selection."""
from collections import Counter
from pathlib import Path
import gzip,json,sys
import pilot as v

def substitute(rows,mode):
    old=rows[:3]
    if mode!="trial" or len(old)<3:return old
    a,b,c=old
    valid=[r for r in rows[3:] if v.eligible(r) and r["price"] is not None
           and r["price"]<min(x["price"] for x in old)
           and r["p"]>=max(c["p"],a["p"]-10)
           and r["worst"]>=c["worst"]
           and r["q"]>=a["q"]-v.QGAP]
    if not valid:return old
    return [a,b,min(valid,key=lambda r:(r["price"],r["rank"]))]

def control(c,rows,mode,arm):
    if mode!="trial": return rows[:3]
    if arm=="blend_only":
        pool=[x for x in rows if v.eligible(x)]
        peak=max(x["p"] for x in pool)
        band=[x for x in pool if x["p"]>=peak-v.GAP]
        top=min(band,key=lambda r:(max(0,r["price"]-c["target"]) if c["target"] else 0,
                      -round(v.ALPHA*r["p"]+(1-v.ALPHA)*r["q"],4),-r["p"],r["id"]))
    else:
        pool=[x for x in rows if v.eligible(x) and x["weak4"]>0]
        top=min(pool,key=lambda r:(-r["p4"],r["rank"]))
    return [top]+[x for x in rows if x["id"]!=top["id"]][:2]

def main(source,out):
    cases=json.loads(gzip.decompress(source.read_bytes()))["cases"]
    items=json.loads((out/"pairs.json").read_bytes())
    table=[]
    diagnostics={}
    for arm in ("blend_only","evidence_only","third_only"):
        recs=[]
        for c,item in zip(cases,items,strict=True):
            rows,_=v.annotate(c)
            if arm=="third_only":
                selected=substitute(rows,item["mode"])
                v.check(selected[:2]==rows[:2] and len(selected)==len(rows[:3]),"unchanged first two")
                if selected!=rows[:3]:
                    v.check(selected[2]["p"]>=rows[2]["p"] and selected[2]["worst"]>=rows[2]["worst"],"preference")
            else:selected=control(c,rows,item["mode"],arm)
            after=v.summary_row(c,selected)
            recs.append(dict(item,v4=after))
            if arm=="third_only":
                old=rows[2] if len(rows)>=3 else None
                new=selected[2] if len(selected)>=3 else None
                table.append(dict(case=item["case"],seed=item["seed"],web=item["web"],changed=old!=new,
                    old_third=old["name"] if old else "",new_third=new["name"] if new else "",
                    old_min=item["v3"].get("min_price"),new_min=after.get("min_price"),
                    old_p=old["p"] if old else "",new_p=new["p"] if new else "",
                    old_q=v.number(old["q"]) if old else "",new_q=v.number(new["q"]) if new else ""))
        diagnostics[arm]={}
        for name,part in (("normal",recs[:60]),("web",recs[80:])):
            valid=[r for r in part if r["v3"]]
            res=v.aggregate(valid)
            if arm!="third_only":
                diagnostics[arm][name]=dict(changed=res["top_changed"],**{k:res["v4"][k] for k in ("full","p","price","q")})
            else:
                diagnostics[arm][name]=res
                for a in ("v3","v4"):
                    q=[]
                    for c,r in zip(cases[:60] if name=="normal" else cases[80:],part,strict=True):
                        if not r[a]:continue
                        lookup={s["id"]:s["q"] for s in c["rows"]}
                        q.append(v.metric(lookup[k] for k in r[a]["ids"]))
                    res[a]["mean_q3"]=v.metric(q)
    for x in items:
        if x["mode"]=="trial" and x["v4"]["id"]!=x["v3"]["id"]:
            c=cases[items.index(x)]
            v.check(x["v4"]["id"] in {r["id"] for r in c["rows"]},"moved out of ranking")
    v.write_csv(out/"third_only.csv",table)
    (out/"diagnostics.json").write_bytes((json.dumps(diagnostics,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode())
    print(diagnostics["blend_only"],diagnostics["evidence_only"])
    for k,d in diagnostics["third_only"].items(): print(k,d["top3_set_changed"],d["v3"]["min_price"],d["v4"]["min_price"],d["v4"]["cheaper"],d["v3"]["mean_q3"],d["v4"]["mean_q3"])
    print(Counter(x["case"] for x in table if x["changed"]))

if __name__=="__main__":main(Path(sys.argv[1]),Path(sys.argv[2]))
