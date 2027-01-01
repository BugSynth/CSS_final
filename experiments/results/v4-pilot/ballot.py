"""Build two counterbalanced, unfilled judgement forms from the primary results."""
from pathlib import Path
import json, gzip, hashlib, csv,sys
from pilot import write_csv
root=Path(__file__).resolve().parent
def build(source,out):
    out.mkdir(exist_ok=True,parents=True)
    cases=json.loads(gzip.decompress(source.read_bytes()))['cases']
    with (root/'validation/results/paired60.csv').open(encoding="utf-8-sig",newline="") as f: res=list(csv.DictReader(f))
    subset=[]
    for c,r in zip(cases,res,strict=True):
        if r['novel_cheaper']=='True' or float(r['p4'])<float(r['p3']):
            key=r["case"]+r["seed"]
            stores={x["id"]:x for x in c["rows"]}
            opts=[stores[r['id3']],stores[r['other_id'] or r['id4']]]
            subset.append((key,c,r,opts))
    def info(s):
        votes='，'.join(f"{k} {p}正/{n}负/{m}混合" for k,(p,n,m) in s["train"].items())
        return f'{s["cuisine"]}，历史人均 {s["price"]:g} 元，{votes}'
    keys=[]
    assert len(subset)==7
    for person in ['A','B']:
        rows=[]
        ordered=sorted(subset,key=lambda x:hashlib.sha256((person+x[0]).encode()).hexdigest())
        for i,(key,c,r,opts) in enumerate(ordered,1):
            pair=sorted(subset,key=lambda x:hashlib.sha256(x[0].encode()).hexdigest(),reverse=True)
            side=(pair.index((key,c,r,opts))+int(person=="B"))%2
            a,b=opts[side],opts[1-side]
            code=person+str(i)
            rows.append(dict(编号=code,原始需求=c['msg'],左侧=info(a),右侧=info(b),
                             选择_左或右或相当或无法判断='',未确认的诉求='',理由=''))
            keys.append(dict(编号=code,任务=r['case'],种子=r['seed'],左侧门店=a['name'],右侧门店=b['name'],
                             原首选位置='左' if not side else '右',另一项='省钱备选' if r['other_id'] else 'V4首选'))
        write_csv(out/(person+'.csv'),rows)
    write_csv(out/'key.csv',keys)
if __name__=='__main__':build(Path(sys.argv[1]),Path(sys.argv[2]))
