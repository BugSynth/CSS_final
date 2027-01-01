import { useEffect, useState, type ReactNode } from "react";
import { MapPin, Table2, X } from "lucide-react";
import { LocationCompare } from "./LocationCompare";
import type { Detail, Session } from "./session";
import type { Picked } from "./shortlist";

type Props={
  ids:string[]; available:Map<string,Picked>; view:Session;
  load:(id:string,signal:AbortSignal)=>Promise<Detail>;
  remove:(id:string)=>void; inspect:(id:string)=>void;
};

const score=(value?:number|null)=>value==null?"—":Number(value.toFixed(2));
export function ShortlistPanel({ids,available,view,load,remove,inspect}:Props) {
  const [map,showMap]=useState(false);
  const [details,setDetails]=useState(new Map<string,Detail|null>());
  const [retry,refresh]=useState(0);
  useEffect(()=>{
    if(map) return;
    const controller=new AbortController();
    for(const id of ids) {
      load(id,controller.signal).catch(()=>null).then(detail=>{
        if(!controller.signal.aborted) setDetails(prev=>new Map(prev).set(id,detail));
      });
    }
    return ()=>controller.abort();
  },[ids,load,retry,map]);
  const picks=ids.map(id=>available.get(id)!);
  const line=(title:string,cell:(item:Picked)=>ReactNode,key=title)=>
    <tr key={key}><th scope="row">{title}</th>{picks.map(item=>
      <td key={item.shop.business_id}>{cell(item)}</td>)}</tr>;
  return <section className="shortlist">
    <div className="short-tools">
      <span>本次聚餐 · {ids.length} 家</span>
      <button className="faint" onClick={()=>showMap(!map)}>
        {map?<><Table2/>返回对比表</>:<><MapPin/>对比收藏位置</>}
      </button>
    </div>
    {picks.some(p=>p.pending) && <p className="short-warning">含待核实餐厅，请先向门店确认限制条件。分数和菜名无法判断过敏风险。</p>}
    {map ? <LocationCompare ids={ids} run={view.run_id} snapshot={view.snapshot_id} inspect={inspect}/> : <>
      <div className="short-scroll" tabIndex={0} role="region" aria-label="收藏餐厅对比表">
        <table>
          <thead><tr><th scope="col">餐厅</th>
            {picks.map(({shop,pending})=><th scope="col" key={shop.business_id}>
              <div><button className="short-name" onClick={()=>inspect(shop.business_id)}>{shop.name}</button>
                <button aria-label={"移除"+shop.name} onClick={()=>remove(shop.business_id)}><X size={15}/></button>
              </div>
              <small data-pending={pending}>{pending?"待核实":"推荐餐厅"}</small>
            </th>)}
          </tr></thead>
          <tbody>
            {line("人均",({shop})=>shop.avg_cost_cny==null?"未知":"¥"+shop.avg_cost_cny)}
            {line("菜系",({shop})=>shop.cuisine||"未标注")}
            {line("综合分",({row})=>score(row.composite_score))}
            {line("偏好分",({row})=>score(row.group_score))}
            {line("质量分",({row})=>score(row.quality_score))}
            {view.request.members.map(({member_id})=>line(member_id+" 匹配",({row})=>{
              const s=row.scores.find(item=>item.member_id===member_id);
              return !s?"—":s.lower===s.upper?score(s.lower):score(s.lower)+"–"+score(s.upper);
            },"member/"+member_id))}
            {line("菜品线索",({shop})=>{
              const d=details.get(shop.business_id);
              if(d===undefined) return "读取中…";
              if(!d) return <button className="faint" onClick={()=>refresh(retry+1)}>重新核对</button>;
              return d.dish_highlights?.slice(0,3).map(item=>item.name).join("、")||"暂无记录";
            })}
            {line("地址",({shop})=>details.get(shop.business_id)?.address||"—")}
            {picks.some(p=>p.pending) && line("待确认",p=>p.pending?p.row.reason:"—")}
          </tbody>
        </table>
      </div>
      <p>点击店名查看依据。成员匹配区间表示现有证据能支持的分数范围，横线表示暂无数据。</p>
    </>}
  </section>;
}
