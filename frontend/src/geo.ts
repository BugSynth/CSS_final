export type Point = {latitude:number; longitude:number};
export function hasPoint(p:{latitude?:number|null; longitude?:number|null}):p is Point {
  return typeof p.latitude==="number" && Math.abs(p.latitude)<=85 &&
    typeof p.longitude==="number" && Math.abs(p.longitude)<=180;
}

const rad = Math.PI/180;
export function distanceKm(a:Point,b:Point) {
  const h = Math.sin((b.latitude-a.latitude)*rad/2)**2 +
    Math.cos(a.latitude*rad)*Math.cos(b.latitude*rad)*Math.sin((b.longitude-a.longitude)*rad/2)**2;
  return 12742*Math.asin(Math.sqrt(Math.min(1,h)));
}

// Web Mercator, world coordinates in units of one tile at zoom zero.
function project(p:Point) {
  return {x:(p.longitude+180)/360, y:(1-Math.asinh(Math.tan(p.latitude*rad))/Math.PI)/2};
}

export function viewport(points:Point[], width:number, height:number, focus:number, extra:number) {
  const xy=points.map(project);
  const xs=xy.map(p=>p.x), ys=xy.map(p=>p.y);
  const left=Math.min(...xs), top=Math.min(...ys);
  const dx=Math.max(...xs)-left, dy=Math.max(...ys)-top;
  const fit=Math.min(15,Math.floor(Math.log2(Math.min((width-80)/dx,(height-80)/dy)/256)));
  const zoom=Math.min(17,fit+extra);
  const center=extra ? xy[focus] : {x:left+dx/2,y:top+dy/2};
  const scale=256*2**zoom;
  const x0=center.x*scale-width/2, y0=center.y*scale-height/2;
  const marks=xy.map(p=>({left:p.x*scale-x0,top:p.y*scale-y0}));
  const tiles=[];
  for(let x=Math.floor(x0/256);x<Math.ceil((x0+width)/256);x++)
    for(let y=Math.floor(y0/256);y<Math.ceil((y0+height)/256);y++)
      tiles.push({left:x*256-x0,top:y*256-y0,path:[zoom,x,y].join("/")+".png"});
  const metersPerPixel=40030228*Math.cos(points[focus].latitude*rad)/scale;
  const meters=[50000,20000,10000,5000,2000,1000,500,200,100,50,20,10].find(n=>n/metersPerPixel<=90)??10;
  return {marks, tiles, zoom, bar:meters/metersPerPixel, label:meters>=1000?meters/1000+" km":meters+" m"};
}

type Pixel = {left:number;top:number};
// Move labels only. The endpoints remain at the projected restaurant locations.
export function placeLabels(marks:Pixel[], width:number, height:number) {
  const placed:Pixel[]=[];
  return marks.map(mark=>{
    const inside=(p:Pixel)=>p.left>=18 && p.top>=18 && p.left<=width-18 && p.top<=height-18;
    if(mark.left<0 || mark.left>width || mark.top<0 || mark.top>height) return null;
    for(let ring=0;ring<=6;ring++) {
      for(let i=0;i<(ring?12:1);i++) {
        const angle=i*Math.PI/6;
        const p={left:mark.left+ring*40*Math.cos(angle),top:mark.top+ring*40*Math.sin(angle)};
        if(!inside(p) || placed.some(q=>Math.hypot(q.left-p.left,q.top-p.top)<37)) continue;
        if(marks.some(q=>q!==mark && Math.hypot(q.left-p.left,q.top-p.top)<20)) continue;
        placed.push(p);
        return p;
      }
    }
    return mark;
  });
}
