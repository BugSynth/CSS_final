"""Offline validation and explanation-only shadow study. No services or app imports."""
import gzip, json, hashlib, sys
from collections import Counter
from statistics import median
from copy import deepcopy
from pathlib import Path
import pilot as v

HERE=Path(__file__).resolve().parent
def sha(x): return hashlib.sha256(x).hexdigest()

def cautions(row):
    # One observation of each requested aspect even when multiple people want it.
    out=[]
    for aspect,(p,n,m) in row['train'].items():
        if p+n+m<2: out.append(aspect+'直接证据不足')
        if n+m: out.append(aspect+'有反向或混合评价')
    return '、'.join(out)

def same_or_better(a,b):
    for first,second in zip(a['directed'],b['directed'],strict=True):
        for (v1,neg),(v2,neg2) in zip(first,second,strict=True):
            if neg!=neg2:return False
            s1=v.direction(v1,neg)
            s2=v.direction(v2,neg2)
            if s2=='FAIL' or (s1=='PASS' and s2!='PASS'):return False
    return True

def cheaper(rows):
    if not rows or not v.eligible(rows[0]):return None
    a=rows[0]
    if a['price'] is None or a['cuisine'] in ('','未知','其它','其他'):return None
    candidates=[x for x in rows[1:] if x['price'] is not None and x['price']<=a['price']-10 and
                x['cuisine']==a['cuisine'] and v.eligible(x) and same_or_better(a,x)
                and (a['q'] is None or x['q']>=a['q']-15)]
    return min(candidates,key=lambda x:(x['price'],x['rank']),default=None)

def assess(c):
    record=v.trial(c)
    base=dict(case=record['case'],seed=record['seed'],mode=record['mode'],sampled=record['sampled'],
              ranking=record['ranking'],pending=record['pending'],ask=record['ask'])
    if record['mode'] in ('ask','pending'):return base
    rows,cue=v.annotate(c)
    a=rows[0]
    b=next(x for x in rows if x['id']==record['v4']['id'])
    cheap=cheaper(rows)
    usable=[x['id'] for x in rows if v.eligible(x)]
    if cheap:
        v.check(cheap['p']+1e-7>=a['p'] and cheap['worst']+1e-7>=a['worst'],'preference lost')
        v.check(cheap['id']!=a['id'] and cheap['price']<=a['price']-10,'cost')
    row=dict(base,scene=cue,v3=a['name'],v4=b['name'],changed=a['id']!=b['id'],
             p3=v.number(a['p']),p4=v.number(b['p']),q3=v.number(a['q']),q4=v.number(b['q']),
             weak3=v.number(a['worst']),weak4=v.number(b['worst']),cost3=a['price'],cost4=b['price'],
             full3=a['p']==100,full4=b['p']==100,notes3=cautions(a),notes4=cautions(b),
             counts3=json.dumps(a['train'],ensure_ascii=False,sort_keys=True),
             comparable=bool(cheap),other=cheap['name'] if cheap else None,other_price=cheap['price'] if cheap else None,
             saved=a['price']-cheap['price'] if cheap else None,other_q=v.number(cheap['q']) if cheap else None,
             notes_other=cautions(cheap) if cheap else None,
             outside_top3=bool(cheap and cheap['id'] not in usable[:3]),
             outside_top2=bool(cheap and cheap['id'] not in usable[:2]),
             novel_cheaper=bool(cheap and not cheaper([x for x in rows if x['id'] in usable[:3]])),
             id3=a['id'],id4=b['id'],other_id=cheap['id'] if cheap else None,
             hold3=record['v3']['unseen_support'],hold4=record['v4']['unseen_support'])
    return row

def report(group):
    ok=[r for r in group if 'v3' in r]
    held=[r for r in ok if r['hold3'] is not None and r['hold4'] is not None]
    savings=[r['saved'] for r in ok if r['saved'] is not None]
    agg=dict(n=len(group),recommend=len(ok),mode=dict(Counter(r['mode'] for r in group)),
             common_hold=len(held),quality_n=sum(r['q3'] is not None for r in ok),
             cheaper_median=median(savings) if savings else None,cheaper_avg=v.metric(savings),
             alternative_without_new_warning=sum(r['comparable'] and not r['notes_other'] for r in ok))
    for k in ('full3','full4','changed','notes3','notes4','comparable','outside_top2','outside_top3','novel_cheaper'):
        agg[k]=sum(bool(r[k]) for r in ok)
    for k in ('p3','p4','q3','q4','cost3','cost4','weak3','weak4','hold3','hold4'):
        agg[k]=v.metric(r[k] for r in (held if k.startswith('hold') else ok))
    for k in ('full','cost','p','q'):
        diff=[r[k+'4']-r[k+'3'] for r in ok if r[k+'3'] is not None]
        agg[k+'_up_equal_down']=[sum(d>0 for d in diff),sum(d==0 for d in diff),sum(d<0 for d in diff)]
    return agg

def evaluate(data,out):
    plan=(HERE/'plan.json').read_bytes()
    spec=json.loads(plan)
    v.check(sha((HERE/'pilot.py').read_bytes())==spec['policy'],'v4 policy drift')
    body=gzip.decompress(data.read_bytes())
    frozen=json.loads(body)
    v.check(frozen['plan']==sha(plan),'different plan')
    cases=frozen['cases']
    v.check([(r['ref']['case'],r['msg'],r['ref']['seed']) for r in cases]==[
        (n,m,s) for n,m in spec['cases'] for s in spec['seeds']],'unpaired')
    rows=[]
    for c in cases:
        before=sha(json.dumps(c,sort_keys=True).encode())
        r=assess(c)
        v.check(sha(json.dumps(c,sort_keys=True).encode())==before,'input changed')
        # No alteration to picks or explanations when held-out votes are hidden.
        probe=deepcopy(c)
        for x in probe['rows']: x['hold']={k:[0,0,0] for k in x['train']}
        rerun=assess(probe)
        v.check(all(r[k]==rerun[k] for k in r if not k.startswith("hold")),'leakage')
        rows.append(r)
    allrows=report(rows)
    stats=dict(input_sha256=sha(body),all=allrows,
               changed_rule=report([r for r in rows if r['mode']=='trial']),
               city={n:report([r for r in rows if r['case'].startswith(n)]) for n in ('北京','上海','成都')},
               by_case={n:report([r for r in rows if r['case']==n]) for n,_ in spec['cases']})
    out.mkdir(parents=True,exist_ok=True)
    (out/'summary.json').write_bytes((json.dumps(stats,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
    keys=list(dict.fromkeys(k for r in rows for k in r))
    v.write_csv(out/'paired60.csv',[{k:r.get(k) for k in keys} for r in rows])
    print(sha(body),allrows)
    for k,r in stats['by_case'].items():
        print(k,r['mode'],r['full3'],r['full4'],r['cost3'],r['cost4'],r['notes3'],r['comparable'],r['novel_cheaper'])
if __name__=="__main__":evaluate(Path(sys.argv[1]),Path(sys.argv[2]))
