"""New scenarios and the separately reported text-filter sensitivity check."""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import argparse, gzip, hashlib, json, subprocess
from capture import DB, REV, SNAPSHOT_HASH, SOURCE, capture, check, digest

def main():
    p=argparse.ArgumentParser()
    p.add_argument("repo")
    p.add_argument("output",type=Path)
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--revised",action="store_true")
    args=p.parse_args()
    here=Path(__file__).resolve().parent
    spec=(here/"plan.json").read_bytes()
    plan=json.loads(spec)
    git=lambda *cmd:subprocess.check_output(["git","-C",str(SOURCE),*cmd]).strip()
    check(git("rev-parse","HEAD").decode()==REV and not git("status","--porcelain","--untracked-files=no"),"pin clean revision")
    with DB.open("rb") as f: check(hashlib.file_digest(f,"sha256").hexdigest()==SNAPSHOT_HASH,"database")
    check(digest((here/"pilot.py").read_bytes())==plan["policy"],"policy changed")
    jobs=[(dict(case=n,seed=i),m,False,args.revised) for n,m in plan["cases"] for i in plan["seeds"]]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        cases=[]
        for i,row in enumerate(pool.map(capture,jobs),1):
            cases.append(row)
            if i%10==0:print(i,flush=True)
    payload=json.dumps(dict(rev=REV,db=SNAPSHOT_HASH,plan=digest(spec),cases=cases),sort_keys=True,
                       ensure_ascii=False,separators=(",",":")).encode()
    args.output.write_bytes(gzip.compress(payload,compresslevel=6,mtime=0))
    print(len(cases),digest(payload),sum(len(c["rows"]) for c in cases))
if __name__=="__main__":main()
