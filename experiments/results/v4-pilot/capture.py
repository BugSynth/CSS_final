"""Run from outside the source tree with its Python environment. Raw reviews stay local."""
from pathlib import Path
import argparse, gzip, hashlib, json, re, sqlite3, subprocess, sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing

REV="cabef815a8d254c2fb3a0d6d6665d759df0723be"
ARCH="e53ffeb3d0a0652ee2ce321ea8d60ad050f33ed23467a2cf800e3199f8365947"
SOURCE=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(SOURCE))
from experiments.replay_options import OUTPUT, CASES, DB, VERSION, SNAPSHOT_HASH, SNAPSHOT_ID
from backend.app.orchestration.local import dispatch
from backend.app.orchestration.sampling import SessionSearch
from backend.app.orchestration.followup import question
from backend.app.schemas.api import AgentInput
from backend.app.schemas.contracts import TaskContext
from backend.app.services.reviews import _signals, review_aspect, _ANY_SIGNAL
from backend.app.orchestration.criteria import direct_quiet

def check(ok,why):
    if not ok: raise ValueError(why)

def digest(b):
    return hashlib.sha256(b).hexdigest()

# One vote per unique text per aspect. Exclude other-store comparisons and
# restrict quiet evidence to direct, non-conditional mentions.
OTHER=re.compile(r"其[它他].{0,5}(?:店|餐厅)|(?:比|不如).{0,10}(?:店|餐厅|馆)|隔壁|别家|别的店")
CONDITION=re.compile(r"人不(?:是)?(?:太|很)?多|人少|没什么人|人很少|人比较少|人不多|没几个人|人流量小")
REVISED=re.compile(r"其[它他].{0,5}(?:店|餐厅)|(?:(?<!性价)比(?!较)|不如).{0,10}(?:店|餐厅|馆)|隔壁|别家|别的店")
def count_votes(db,k,ids,aspects,other):
    train,unseen={},{}
    for rid,t in db.execute("SELECT review_id,content FROM review WHERE business_id=? ORDER BY review_id",(k,)):
        text=re.sub(r"\s+","",t or "")
        if text:
            (train if rid in ids else unseen).setdefault(text,t)
    result=[]
    for index,batch in enumerate((train,unseen)):
        counts={a:[0,0,0] for a in sorted(aspects)}
        for norm,t in batch.items():
            if index and norm in train: continue
            if not _ANY_SIGNAL.search(t): continue
            votes=defaultdict(set)
            for clause in re.split(r"[。！？!?\n；;]",t):
                if not _ANY_SIGNAL.search(clause) or other.search(clause): continue
                for aspect,yes in _signals(clause):
                    if aspect not in aspects: continue
                    if aspect=="安静" and (not direct_quiet(clause) or CONDITION.search(clause)): continue
                    votes[aspect].add(yes)
            for a,signs in votes.items():
                counts[a][2 if len(signs)>1 else int(False in signs)]+=1
        result.append(counts)
    return len(train),result[0],result[1]

def capture(job):
    ref,msg,web,*revised=job
    name,seed=ref["case"],ref["seed"]
    ctx=TaskContext(session_id="options",run_id="test",task_id="1",snapshot_id=SNAPSHOT_ID,request_version=1)
    req=dispatch("requirement",AgentInput(context=ctx,message=msg)).data
    search=SessionSearch(req,SNAPSHOT_ID,DB,seed)
    data=search.finish(search.first())
    rec=dispatch("recommendation",AgentInput(context=ctx,request=req,insights=data)).data
    audit=dispatch("verification",AgentInput(context=ctx,request=req,insights=data,recommendation=rec))
    check(audit.success and audit.data.verdict=="PASS" and rec.scoring_config_version==VERSION,(name,seed,"audit"))
    got=dict(case=name,seed=seed,sampled=len(data.candidates),ranking=len(rec.ranking),pending=len(rec.pending),
        first=rec.ranking[0].business_id if rec.ranking else None,
        full=sum(bool(d.scores) and all(s.lower==100 for s in d.scores) for d in rec.ranking),
        ask=bool(question(req,data,rec)),sample_sha256=digest(data.model_dump_json().encode()),
        result_sha256=digest(rec.model_dump_json().encode()))
    if "ranking" in ref:
        check(got==ref,(name,seed,"V3 archive mismatch",got,ref))
    else:
        check(req.city==name[:2] and req.max_avg_cost_cny and len(req.members) in {2,3},(name,req))
        ref=got
    shops={s.business_id:s for s in data.candidates}
    reviews=defaultdict(set)
    for e in data.evidence:
        if e.field=="content": reviews[e.business_id].add(e.review_id)
    matches=defaultdict(dict)
    for m in data.matches:
        matches[m.business_id][(m.member_id,m.preference)]=m.verdict if m.evidence_refs else "UNKNOWN"
    members=[]
    for m in req.members:
        wants=[]
        for p,w in (m.preferences | dict.fromkeys(m.dislikes,1)).items():
            if w: wants.append([p,review_aspect(p),w,p in m.dislikes])
        members.append([m.member_id,wants])
    aspects={a for _,ws in members for _,a,_,_ in ws if a}
    rows=[]
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        for d in rec.ranking:
            k=d.business_id
            s=shops[k]
            n,train,hold=count_votes(db,k,reviews[k],aspects,REVISED if revised and revised[0] else OTHER)
            check(all(x=="PASS" for x in d.constraints.values()),"constraint")
            votes=[[matches[k][who,p] for p,*_ in ws] for who,ws in members]
            rows.append(dict(id=k,name=s.name,cuisine=s.cuisine,price=s.avg_cost_cny,p=d.group_score,
                worst=min(t.lower for t in d.scores),q=d.quality_score,fields=d.quality_fields,
                votes=votes,n=n,train=train,hold=hold))
    return dict(ref=ref,msg=msg,web=web,members=members,cap=req.max_avg_cost_cny,target=req.target_avg_cost_cny,
                rows=rows,pending_order_sha=digest(json.dumps([d.business_id for d in rec.pending]).encode()))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("repo")
    parser.add_argument("output",type=Path)
    parser.add_argument("--workers",type=int,default=3)
    args=parser.parse_args()
    git=lambda *cmd:subprocess.check_output(["git","-C",str(SOURCE),*cmd]).strip()
    check(git("rev-parse","HEAD").decode()==REV and not git("status","--porcelain","--untracked-files=no"),"use clean pinned tree")
    with DB.open("rb") as f: check(hashlib.file_digest(f,"sha256").hexdigest()==SNAPSHOT_HASH,"database")
    raw=OUTPUT.read_bytes()
    check(digest(raw)==ARCH,"v3 manifest")
    doc=json.loads(raw)
    examples=re.findall(r'^  \["(.+?)", "(.+?)", \w+\],$',(SOURCE/"frontend/src/Workspace.tsx").read_text("utf8"),re.M)
    check(doc["examples"]==list(map(list,examples)) and len(examples)==9,"UI")
    tests=[(n,m,i,False) for n,m in CASES for i in range(10)]+[(n,m,0,True) for n,m in examples]
    jobs=[]
    for r,(n,m,i,w) in zip(doc["pairs"]+doc["after"],tests,strict=True):
        check((r["case"],r["seed"])==(n,i),"input")
        jobs.append((r,m,w))
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        records=[]
        for i,row in enumerate(pool.map(capture,jobs),1):
            records.append(row)
            if i%10==0: print(i,flush=True)
    payload=json.dumps(dict(rev=REV,db=SNAPSHOT_HASH,manifest=ARCH,cases=records),
        sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
    args.output.write_bytes(gzip.compress(payload,compresslevel=6,mtime=0))
    print(len(records),digest(payload),sum(len(r["rows"]) for r in records))

if __name__=="__main__": main()
