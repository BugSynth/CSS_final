import { useEffect, useRef, useState } from "react";
import { Map, Minus, Plus } from "lucide-react";
import { distanceKm, hasPoint, placeLabels, viewport, type Point } from "./geo";
import type { Detail } from "./session";

type Located = Detail & Point;
type Props = {
  ids:string[];
  load:(id:string,signal:AbortSignal)=>Promise<Detail>;
  inspect:(id:string)=>void;
};

export function LocationCompare({ids,load,inspect}:Props) {
  const [places,setPlaces]=useState<Located[]>();
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    setPlaces(undefined);
    Promise.allSettled(ids.map(id=>load(id,controller.signal))).then(results=>{
      if(controller.signal.aborted) return;
      const found:Located[]=[];
      for(const result of results) {
        if(result.status==="fulfilled" && hasPoint(result.value)) found.push(result.value);
      }
      setPlaces(found);
    });
    return ()=>controller.abort();
  },[ids,load,retry]);
  if(!places) return <p role="status">正在核对门店位置…</p>;
  return <>
    {places.length<ids.length && <p role="status">部分位置缺失或无法核验，已隐藏对应门店。
      <button className="faint" onClick={()=>setRetry(n=>n+1)}>重试</button></p>}
    {places.length>0 && <LocationView places={places} inspect={inspect}/>}
  </>;
}

function LocationView({places,inspect}:{places:Located[];inspect:Props["inspect"]}) {
  const [focus,choose]=useState(0);
  const [extra,zoom]=useState(0);
  const [layer,setLayer]=useState<"off"|"on"|"failed">("off");
  const frame=useRef<HTMLDivElement>(null);
  const [width,measure]=useState(0);
  useEffect(()=>{
    const observer=new ResizeObserver(([entry])=>measure(entry.contentRect.width));
    observer.observe(frame.current!);
    return ()=>observer.disconnect();
  },[]);
  const active=places[focus];
  const height=240;
  const map=width>100 ? viewport(places,width,height,focus,extra) : null;
  const labels=map ? placeLabels(map.marks,width,height) : [];
  const online=layer==="on";
  return <div className="location-view">
    <div className="map-actions">
      <button className="faint" aria-pressed={online} onClick={()=>setLayer(online?"off":"on")}>
        <Map size={15}/>{online?"关闭街道地图":"加载街道地图"}
      </button>
      <button className="faint" onClick={()=>zoom(0)} disabled={!extra}>看全图</button>
      <button className="faint" aria-label="缩小地图" disabled={!extra} onClick={()=>zoom(extra-1)}><Minus size={15}/></button>
      <button className="faint" aria-label="放大地图" disabled={!map || map.zoom>=17} onClick={()=>zoom(extra+1)}><Plus size={15}/></button>
    </div>
    <div ref={frame} className="map-frame" style={{height}} role="group" aria-label="餐厅相对位置">
      {map && <>
        {online && map.tiles.map(tile=><img key={tile.path} alt="" width="256" height="256" draggable={false}
          style={{left:tile.left,top:tile.top}} src={"https://tile.openstreetmap.org/"+tile.path}
          onError={()=>setLayer("failed")}/>)}
        <span className="map-north">↑ 北</span>
        <span className="map-scale" style={{width:map.bar}}>{map.label}</span>
        <svg className="map-leaders" width={width} height={height} aria-hidden="true">
          {labels.map((label,i)=>{
            const point=map.marks[i];
            return label && label!==point && (label.left!==point.left || label.top!==point.top) &&
              <g key={i}><line x1={point.left} y1={point.top} x2={label.left} y2={label.top}/>
                <circle cx={point.left} cy={point.top} r={3}/></g>;
          })}
        </svg>
        {labels.map((point,i)=>point &&
          <button className="map-pin" key={places[i].business.business_id} aria-pressed={i===focus}
            aria-label={"定位"+places[i].business.name} title={places[i].business.name}
            style={point} onClick={()=>choose(i)}>{i+1}</button>)}
      </>}
    </div>
    {online && <div className="attribution">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a></div>}
    <p className="location-note" role="status">{layer==="failed"?"街道地图加载失败，已恢复相对位置图。":online?
      "原始坐标系未标明，街道落点可能偏移，请核对地址。":"离线相对位置图。加载街道地图时会向 OpenStreetMap 请求当前区域的地图图片。"}</p>
    <div className="map-focus">
      <div><strong>{active.business.name}</strong><br/>{active.address || "地址暂缺"}</div>
      <button className="faint" onClick={()=>inspect(active.business.business_id)}>门店详情</button>
    </div>
    <p>选择门店，查看其他餐厅与它的近似直线距离。</p>
    <div className="map-options">
      {places.map((place,i)=>{
        const distance=distanceKm(active,place);
        return <button key={place.business.business_id} aria-pressed={i===focus} onClick={()=>choose(i)}>
          <b>{i+1}</b><span>{place.business.name}</span>
          <small>{i===focus?"当前选择":distance<0.1?"不足 100 米":"约 "+distance.toFixed(1)+" 公里"}</small>
        </button>;
      })}
    </div>
  </div>;
}
