"""v4 pilot on frozen v3 evidence. No application imports or external services."""
import csv, gzip, hashlib, io, json, sys
from itertools import combinations
from pathlib import Path
from statistics import mean
from math import fsum

VERSION="v4-pilot-1"
WEIGHT={"flavor":20, "environment":10, "service":10}
DROP={"口味":"flavor","环境":"environment","安静":"environment","服务":"service"}
SCENES=(("约会","environment"),("叙旧","environment"),("生日","environment"),
        ("家庭","service"),("午饭","service"),("下班","service"))
ALPHA=.75
GAP=12.5
QGAP=15
def check(ok,detail):
    if not ok: raise ValueError(detail)

def number(x):
    return None if x is None else round(x,4)

def metric(seq):
    xs=[x for x in seq if x is not None]
    return number(mean(xs)) if xs else None

def direction(v,neg):
    if not neg:return v
    return {"PASS":"FAIL","FAIL":"PASS","UNKNOWN":"UNKNOWN"}[v]

def axes(c):
    explicit={DROP[a] for _,terms in c["members"] for _,a,_,_ in terms if a in DROP}
    residual={k:w for k,w in WEIGHT.items() if k not in explicit}
    cue=next((fld for word,fld in SCENES if word in c["msg"]),None)
    adjusted=residual.copy()
    if cue in adjusted: adjusted[cue]*=1.25
    return residual,adjusted,cue if residual!=adjusted else None

def confidence(counts,negative):
    pos,neg,both=counts
    if negative: pos,neg=neg,pos
    n=pos+neg+both
    if n<2: return 0.0
    return (pos+.5*both)/(n+2)

def quality(fields,weights):
    if not weights:return None
    return fsum((fields[k] or 0)*w for k,w in weights.items())/sum(weights.values())

def grade(c,row,weights):
    # Distinct explicit goals inside the preference term only. Equal aliases
    # within a member collapse by max weight. Group fairness retains each diner.
    grades=[]
    for (_,terms),vs in zip(c["members"],row["votes"],strict=True):
        by_goal={}
        for (p,a,w,neg),v in zip(terms,vs,strict=True):
            x=confidence(row["train"][a],neg) if a else float(direction(v,neg)=="PASS")
            goal=(a or p,neg)
            if goal not in by_goal or by_goal[goal][0]<w: by_goal[goal]=(w,x)
        if by_goal:
            grades.append(100*fsum(w*x for w,x in by_goal.values())/fsum(w for w,x in by_goal.values()))
    p=(mean(grades)+min(grades))/2
    q=quality(row["fields"],weights)
    return dict(row,p4=number(p),q4=number(q),weak4=number(min(grades)),
                s4=number(ALPHA*p+(1-ALPHA)*q) if q is not None else None)

def eligible(r):
    return r["worst"]>0 and all(direction(v,neg)!="FAIL" for vs in r["directed"]
                               for v,neg in vs)
def annotate(c):
    base,weights,cue=axes(c)
    rows=[]
    for i,r in enumerate(c["rows"]):
        check(set(r["fields"])==set(base),"explicit aspect leaked into Q")
        check(number(quality(r["fields"],base))==number(r["q"]),"v3 Q mismatch")
        check(c["cap"] is None or r["price"]<=c["cap"],"price cap")
        direct=[[(v,neg) for v,(_,_,_,neg) in zip(vs,terms,strict=True)]
                for (_,terms),vs in zip(c["members"],r["votes"],strict=True)]
        rows.append(grade(c,dict(r,rank=i+1,directed=direct),weights))
    return rows,cue

def choose(c,rows):
    # Keep pending, rejected, interactive, and v3 fallback orders unchanged.
    if c["ref"]["ask"]:return rows[:3],["保留追问"]*min(3,len(rows)),"ask"
    if not rows:return [],[],"pending"
    if rows[0]["q"] is None:return rows[:3],["原顺序"]*min(3,len(rows)),"noQ"
    pool=[r for r in rows if eligible(r) and r["weak4"]>0]
    if not pool:return rows[:3],["证据不足沿用"]*min(3,len(rows)),"noSupport"
    peak=max(r["p4"] for r in pool)
    band=[r for r in pool if r["p4"]>=peak-GAP]
    target=c["target"]
    def over(r):return max(0,r["price"]-target) if target else 0
    pick=min(band,key=lambda r:(over(r),-r["s4"],-r["p4"],r["id"]))
    selected=[pick]
    roles=["综合首选"]
    # Price and diversity do not add any points. Alternative slots are
    # conditional recommendations, not a second price/quality bonus.
    left=[r for r in pool if r["id"]!=pick["id"] and r["p4"]>=peak-2*GAP]
    if left:
        if pick["p4"]<peak:
            second=min(left,key=lambda r:(-r["p4"],-r["q4"],r["id"]))
            roles.append("偏好备选")
        else:
            second=min(left,key=lambda r:(-r["q4"],-r["p4"],r["id"]))
            roles.append("品质备选")
        selected.append(second)
        left=[r for r in left if r["id"]!=second["id"]]
        cheap=[r for r in left if r["price"] is not None and pick["price"] is not None
               and r["price"]<pick["price"] and r["q4"]>=pick["q4"]-QGAP]
        if cheap:
            selected.append(min(cheap,key=lambda r:(r["price"],-r["s4"],r["id"])))
            roles.append("省钱备选")
        elif left:
            selected.append(min(left,key=lambda r:(-r["s4"],r["id"])))
            roles.append("其他备选")
    return selected,roles,"trial"

def evidence(c,r):
    # Held-out votes never enter selection. Count a shared aspect once.
    wanted={(a,neg) for _,terms in c["members"] for _,a,_,neg in terms if a}
    n=test=positive=0
    for a,neg in sorted(wanted):
        n+=int(sum(r["train"][a])>=2)
        p,m,b=r["hold"][a]
        test+=p+m+b
        positive+=(m if neg else p)+.5*b
    return (n/len(wanted) if wanted else None,positive/test if test else None,test)

def summary_row(c,chosen):
    if not chosen:return {}
    r=chosen[0]
    cov,hold,nt=evidence(c,r)
    prices=[s["price"] for s in chosen if s["price"] is not None]
    return dict(id=r["id"],name=r["name"],p=number(r["p"]),worst=number(r["worst"]),q=number(r["q"]),
        price=r["price"],confidence_p=r["p4"],full=int(r["p"]==100),coverage=number(cov),
        unseen_support=number(hold),unseen_votes=nt,slots=len(chosen),
        full3=sum(x["p"]==100 for x in chosen),mean_p3=metric(x["p"] for x in chosen),
        min_price=min(prices) if prices else None,span=max(prices)-min(prices) if prices else None,
        cuisines=len({x["cuisine"] for x in chosen}),
        cheaper=int(any(x["price"]<r["price"] and eligible(x) and x["p"]>=r["p"]-10
                        and (x["q"] is None or x["q"]>=r["q"]-QGAP) for x in chosen[1:])),
        ids=[x["id"] for x in chosen])

def trial(c):
    rows,cue=annotate(c)
    chosen,roles,mode=choose(c,rows)
    r=c["ref"]
    check(len(rows)==r["ranking"] and len(set(x["id"] for x in chosen))==len(chosen),"bucket")
    if mode!="trial":check(chosen==rows[:3],"locked")
    else:check(all(eligible(x) and x["weak4"]>0 for x in chosen),"weak or conflict")
    if r["case"].startswith("过敏"):check(not chosen and r["pending"]>0,"allergy")
    if r["case"]=="菜系冲突":check(mode=="ask","choice")
    old=rows[:3]
    a,b=summary_row(c,old),summary_row(c,chosen)
    check(a.get("id")==r["first"],"v3 top")
    return dict(case=r["case"],seed=r["seed"],web=c["web"],mode=mode,scene_axis=cue,
                sampled=r["sampled"],ranking=len(rows),pending=r["pending"],ask=r["ask"],
                v3=a,v4=b,roles=roles,options=[dict(role=role,**{k:x[k] for k in
                  ("name","id","rank","cuisine","price","p","q","p4","q4","s4","train")})
                    for role,x in zip(roles,chosen,strict=True)])

def ratio(a,b):
    return number(a/b) if b else None

def stable(items,arm):
    pairs=list(combinations((x[arm] for x in items),2))
    return dict(top1_same=metric(a["id"]==b["id"] for a,b in pairs),
                jaccard=metric(len(set(a["ids"])&set(b["ids"]))/len(set(a["ids"])|set(b["ids"])) for a,b in pairs))

def aggregate(items):
    ix=[x for x in items if x["mode"] not in ("ask","pending")]
    result=dict(n=len(ix),top_changed=sum(x["v3"]["id"]!=x["v4"]["id"] for x in ix),
                top3_set_changed=sum(set(x["v3"]["ids"])!=set(x["v4"]["ids"]) for x in ix))
    for arm in ("v3","v4"):
        a=[x[arm] for x in ix]
        result[arm]=dict(full=sum(r["full"] for r in a),n_quality=sum(r["q"] is not None for r in a),
            cheaper=sum(r["cheaper"] for r in a),three=sum(r["slots"]==3 for r in a),
            test_n=sum(r["unseen_votes"]>0 for r in a),
            **{k:metric(r[k] for r in a) for k in ("p","worst","q","price","confidence_p","coverage",
                                                "unseen_support","mean_p3","full3","min_price","span","cuisines")})
    for key in ("p","worst","q","price","unseen_support","min_price","coverage"):
        d=[number(x["v4"][key]-x["v3"][key]) for x in ix if None not in (x["v4"][key],x["v3"][key])]
        result[key+"_paired"]=dict(up=sum(v>0 for v in d),same=d.count(0),down=sum(v<0 for v in d),delta=metric(d))
    return result

def write_csv(file,rows):
    buf=io.StringIO()
    writer=csv.DictWriter(buf,fieldnames=list(rows[0]),lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    file.write_bytes(buf.getvalue().encode("utf-8-sig"))

def run(source,out):
    payload=gzip.decompress(source.read_bytes())
    data=json.loads(payload)
    items=[trial(c) for c in data["cases"]]
    old,web=items[:80],items[80:]
    check(len(items)==89 and sum(x["web"] for x in items)==9,"input size")
    check(sum(x["mode"]=="ask" for x in old)==10 and sum(x["mode"]=="pending" for x in old)==10,"guards")
    stats=dict(version=VERSION,source=hashlib.sha256(payload).hexdigest(),normal=aggregate(old),web=aggregate(web),
        changed_pool=aggregate([x for x in old if x["mode"]=="trial"]),cases={})
    for i in range(0,60,10):
        group=old[i:i+10]
        stats["cases"][group[0]["case"]]=dict(aggregate(group),stability={arm:stable(group,arm) for arm in ("v3","v4")})
    out.mkdir(parents=True,exist_ok=True)
    for name,body in [("summary",stats),("pairs",items)]:
        (out/(name+".json")).write_bytes((json.dumps(body,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())
    for name,part in [("historical80",old),("web9",web)]:
        flat=[]
        for x in part:
            row={k:v for k,v in x.items() if k not in ("v3","v4","options","roles")}
            for arm in ("v3","v4"):
                for k,v in x[arm].items():
                    row[arm+"_"+k]="|".join(v) if k=="ids" else v
            row["v4_list"]=" | ".join(y["role"]+" "+y["name"]+" ¥"+str(y["price"]) for y in x["options"])
            flat.append(row)
        write_csv(out/(name+".csv"),flat)
    print(stats["normal"],stats["web"],sep="\n")

if __name__=="__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]))
