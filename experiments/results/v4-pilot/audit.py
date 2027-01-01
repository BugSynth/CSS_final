"""Independent checks and comparisons using the same v3 anchor. Offline, stdlib only."""
import gzip,hashlib,itertools,json,sys
from pathlib import Path
from statistics import mean
from copy import deepcopy
import pilot as v

def display(xs):
    return round(mean(xs),5) if xs else None

def approved(r):
    for (_,wants),votes in zip(case["members"],r["votes"],strict=True):
        if not wants: continue
        for (_,_,_,neg),vote in zip(wants,votes,strict=True):
            if vote==("PASS" if neg else "FAIL"):return False
    return r["worst"]>0

def anchor_ok(x,a):
    return approved(x) and x["price"]<a["price"] and x["p"]>=a["p"]-10 and (
        a["q"] is None or x["q"]>=a["q"]-15)

def enough(r):
    return bool(r["train"]) and all(sum(n)>=2 for n in r["train"].values())

def paired(idx):
    out={}
    for arm in ("v3","v4"):
        slots=[]; prices=[]; lower=valid=all_evidence=review_cases=0
        for i in idx:
            global case
            case=cases[i]
            rows=case["rows"]
            baseline=[r for r in rows if approved(r)][:3]
            if arm=="v3": chosen=baseline
            else: chosen=[r for r in rows if r["id"] in pairs[i][arm]["ids"] and approved(r)]
            if rows[0]["train"]:
                review_cases+=1
                top=next(x for x in rows if x["id"]==pairs[i][arm]["id"])
                all_evidence+=int(enough(top))
            valid+=int(len(chosen)==3)
            slots.append(len(chosen))
            prices.append(min(x["price"] for x in chosen))
            lower+=int(any(anchor_ok(x,rows[0]) for x in chosen))
        out[arm]=dict(cheaper_fixed=lower,usable_three=valid,usable_slots=sum(slots),mean_min=display(prices),
                      review_cases=review_cases,all_evidence=all_evidence)
    return out

def test(origin,out):
    global cases,pairs,case
    raw=gzip.decompress(origin.read_bytes())
    v.check(hashlib.sha256(raw).hexdigest()=="8032f985a6fef9762a6a74c37f7601653e3c19cea7d28e56fe1d2c19e275fe95","frozen digest")
    cases=json.loads(raw)["cases"]
    pairs=json.loads((out/"pairs.json").read_bytes())
    v.check(len(cases)==len(pairs)==89,"size")
    v.check(v.confidence([10,1,0],False)>v.confidence([2,0,0],False)>v.confidence([1,0,0],False),"confidence")
    v.check(v.confidence([2,0,0],True)==0 and v.confidence([0,2,0],True)==.5,"negative")
    ablated=0
    for i,(case,rec) in enumerate(zip(cases,pairs,strict=True)):
        v.check(rec==v.trial(case),i)
        copy=deepcopy(case)
        for row in copy["rows"]: row["hold"]={a:[0,120,0] for a in row["hold"]}
        alt=v.trial(copy)
        v.check(alt["v4"].get("ids")==rec["v4"].get("ids"),"leakage")
        wants={a for _,ws in case["members"] for _,a,_,_ in ws}
        expected=set()
        for axis,signals in (("flavor",{"口味"}),("environment",{"安静","环境"}),("service",{"服务"})):
            if not signals.intersection(wants):expected.add(axis)
        for row in case["rows"]:
            v.check(set(row["fields"])==expected,"duplicate quality field")
            member=[]
            for (_,ws),vs in zip(case["members"],row["votes"],strict=True):
                if not ws:continue
                s=sum(w for (_,_,w,neg),val in zip(ws,vs,strict=True) if val==("FAIL" if neg else "PASS"))
                member.append(100*s/sum(w for _,_,w,_ in ws))
            v.check(abs(row["p"]-(mean(member)+min(member))/2)<1e-8 and abs(row["worst"]-min(member))<1e-8,"baseline")
        if rec["mode"]=="trial":
            rm=deepcopy(case)
            rm["msg"]=""
            ablated+=int(v.trial(rm)["v4"]["ids"]!=rec["v4"]["ids"])
            for r in rec["options"]:
                v.check(approved(case["rows"][r["rank"]-1]),"unacceptable")
        else:
            v.check(rec["v3"]==rec["v4"],"changed locked set")
    # Adding the same member preference under an alias should not change its score.
    clone=deepcopy(cases[0])
    baseline=v.annotate(clone)[0][0]
    for j,(_,ws) in enumerate(clone["members"]):
        if ws and ws[0][1]:
            ws.append(["同义项",*ws[0][1:]])
            for rr in clone["rows"]:rr["votes"][j].append(rr["votes"][j][0])
    v.check(v.annotate(clone)[0][0]["p4"]==baseline["p4"],"alias")
    report={"normal":paired(range(60)),"web":paired([i for i in range(80,89) if pairs[i]["v3"]]),
            "scene_list_changes":ablated,"v3_verified":len(cases),"rows":sum(len(c["rows"]) for c in cases)}
    for arm in ("v3","v4"):
        repeat=[]; jacc=[]
        for j in range(0,60,10):
            for a,b in itertools.combinations([x[arm] for x in pairs[j:j+10]],2):
                repeat.append(a["id"]==b["id"])
                jacc.append(len(set(a["ids"])&set(b["ids"]))/len(set(a["ids"])|set(b["ids"])))
        report[arm]=dict(seed_pairs=len(repeat),same_top=sum(repeat),avg_jaccard=display(jacc))
    for title,group in [("normal",pairs[:60]),("web",pairs[80:])]:
        common=[p for p in group if all(p[k].get("unseen_votes",0) for k in ("v3","v4"))]
        report[title]["common_test"]=dict(n=len(common),**{k:display([p[k]["unseen_support"] for p in common]) for k in ("v3","v4")})
    (out/"audit.json").write_bytes((json.dumps(report,indent=2,sort_keys=True)+"\n").encode())
    print(report)

if __name__=="__main__": test(Path(sys.argv[1]),Path(sys.argv[2]))
