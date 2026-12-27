// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// First station (or observation time) at or beyond the cursor.
function trackIndex(points,value){
  let lo=0,hi=points.length;
  while(lo<hi){const mid=(lo+hi)>>1;if(points[mid][0]<value)lo=mid+1;else hi=mid}
  return lo;
}

// Preserve the course's scale and invert only the local north axis for canvas.
const trackScene=(()=>{
  const {line:route,gates_m,length_m}=data.track;
  const xs=route.map(p=>p[1]),ys=route.map(p=>p[2]);
  const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
  const scale=Math.min(351/(x1-x0),230/(y1-y0));
  const path=route.map(([s,x,y])=>[s,212+(x-(x0+x1)/2)*scale,221-(y-(y0+y1)/2)*scale]);
  function point(s){
    const i=Math.max(1,trackIndex(path,s)),[a,x,y]=path[i-1],[b,u,v]=path[i];
    const t=(s-a)/(b-a);
    return [x+t*(u-x),y+t*(v-y),Math.atan2(v-y,u-x)];
  }
  const sectors=gates_m.map((s,i)=>{
    const end=gates_m[i+1]??length_m,p=new Path2D(),[x,y]=point(s),[u,v]=point(end);
    p.moveTo(x,y);
    for(const [d,a,b] of path)if(d>s&&d<end)p.lineTo(a,b);
    p.lineTo(u,v);return p;
  });
  return {point,sectors};
})();

function trackMarker(x,y,reference){
  if(reference){
    g.save();g.translate(x,y);g.rotate(pi/4);
    for(const [c,w] of [[ink,6],[amber,3]]){g.strokeStyle=c;g.lineWidth=w;g.strokeRect(-9,-9,18,18)}
    g.restore();
  }else{
    g.beginPath();g.arc(x,y,7,0,2*pi);g.fillStyle=blue;g.fill();
    arc(x,y,7,ink,2);arc(x,y,3,paper,2);
  }
}
function trackMap(f){
  const {gates_m,length_m}=data.track,{point,sectors}=trackScene;
  label('VIRTUAL CIRCUIT',22,73,16,paper);label(fixed(length_m/1000,3)+' km   /   CCW',405,73,15,muted,'right');
  for(let x=24;x<415;x+=20)for(let y=98;y<362;y+=20)rect(x,y,1.5,1.5,rule);
  g.save();g.lineJoin='round';g.lineCap='round';
  for(const width of [15,7])sectors.forEach((path,i)=>{
    g.lineWidth=width;g.strokeStyle=width===15?dark:i+1===f.sector?blue:muted;g.stroke(path);
  });
  g.restore();
  gates_m.forEach((s,i)=>{
    const [x,y,a]=point(s),[u,v,b]=point(s+110);
    g.save();g.translate(u,v);g.rotate(b);
    line(-4,-5,3,0,ink,3);line(-4,5,3,0,ink,3);g.restore();
    g.save();g.translate(x,y);g.rotate(a);
    if(i){line(0,-15,0,15,ink,7);line(0,-14,0,14,paper,3)}
    else for(let n=0;n<6;n++)for(let j=0;j<2;j++)rect(j*5-5,n*5-15,5,5,(n+j)%2?paper:ink);
    g.restore();
    const [dx,dy]=[[0,29],[25,32],[45,19]][i];
    label(i?'S'+(i+1)+' · '+s:'S/F',x+dx,y+dy,14,paper,'center');
  });
  const other=f.reference_distance_m;
  if(other!=null){const [x,y]=point(other);trackMarker(x,y,true)}
  if(f.distance_m!=null){const [x,y]=point(f.distance_m);trackMarker(x,y,false)}
  line(20,382,407,382);label('EQUAL ELAPSED',22,402,13);
  trackMarker(166,402,false);label('LAP '+pad2(f.lap),182,402,15,blue);
  trackMarker(277,402,true);label(inDrill()?'DAY BEST':'SESSION BEST',300,402,14,amber);
  line(425,62,425,411);
  label('LAP '+pad2(f.lap),445,73,16,blue);label('S'+f.sector,616,73,16,paper,'right');
  number(lapTime(f.elapsed_ms),530,111,33,172);
  for(const [y,name,s,c] of [[161,'POSITION',f.distance_m,blue],[239,other===length_m?'BEST · FINISH':'BEST',other,amber]]){
    label(name,445,y,14,c);label('m',616,y,14,muted,'right');number(fixed(s,1),530,y+35,34,172,c);
  }
  line(445,309,616,309);label('DELTA',445,333,15);label('s',616,333,15,muted,'right');
  number(delta(f.delta_ms),530,377,43,172,deltaColor(f.delta_ms));
}

let historyRow=0,historyCursor=null;
function historyDetail(){return historyCursor!=null}
function historyRows(f){
  // Derive visibility again on seek, including when rewound inside a detail view.
  const rows=data.track.laps.filter(r=>r.lap<f.lap);
  historyRow=Math.min(historyRow,rows.length-1);
  if(historyDetail())historyCursor=Math.min(historyCursor,Math.max(...rows.map(r=>r.duration_ms)));
  return rows;
}
function historyAction(action,f){
  const rows=historyRows(f);
  if(action==='forward'||action==='back')historyRow=(historyRow+(action==='forward'?-1:1)+rows.length)%rows.length;
  else if(action==='accept'&&!historyDetail())historyCursor=Math.min(15000,rows[historyRow].duration_ms);
  else if(action==='cancel'&&historyDetail())historyCursor=null;
  else if(historyDetail()&&(action==='left'||action==='right')){
    historyCursor=clamp(historyCursor+(action==='left'?-1000:1000),0,Math.max(...rows.map(r=>r.duration_ms)));
  }else return false;
  return true;
}
function historyHints(){
  const select=['back','↑ ↓','D-PAD','LAP'];
  return historyDetail()?[
    select,['left','←','←','−1s'],['right','→','→','+1s'],['cancel','ESC','B','BACK']
  ]:[
    ['next','Z C','L2 R2','PAGE'],select,['accept','ENTER','A','DETAIL'],
    ['play','SPACE','Y',paused?'PLAY':'PAUSE'],['list','TAB','SELECT','LIST']
  ];
}
function historyList(f,rows){
  label('RUNNING   /   LAP '+pad2(f.lap),22,78,17,blue);
  number(lapTime(f.elapsed_ms),312,78,32,205);
  label('Δ',449,78,18);number(delta(f.delta_ms),552,78,26,128,deltaColor(f.delta_ms));
  line(20,108,620,108);
  const cols=[51,163,291,375,459,566];
  ['LAP','TIME','S1 / s','S2 / s','S3 / s','Δ BEST'].forEach((s,i)=>label(s,cols[i],133,14,muted,'center'));
  rows.forEach((row,i)=>{
    const focus=i===historyRow,y=rows.length===1?202:177+58*i,d=row.duration_ms-f.best_ms;
    if(focus){rect(20,y-25,600,50,dark);rect(20,y-25,4,50,blue)}
    label(pad2(row.lap),cols[0],y,21,focus?blue:paper,'center');
    number(lapTime(row.duration_ms),cols[1],y,26,142);
    row.splits_ms.forEach((t,j)=>label(fixed(t/1000,3),cols[2+j],y,18,paper,'center'));
    label(d===0?'BEST':delta(d),cols[5],y,19,d===0?good:deltaColor(d),'center');
  });
  const row=rows[historyRow];
  line(20,274,620,274);label('LAP '+pad2(row.lap)+'   /   SPEED',22,298,16,blue);
  label('km/h',615,298,15,muted,'right');
  for(const [i,k] of ['min','avg','max'].entries()){
    const x=116+i*204;
    if(i)line(x-102,319,x-102,407);
    label(k.toUpperCase(),x,334,15,muted,'center');number(fixed(row.stats_kmh[k],1),x,378,44,167);
  }
}
function historySpeed(row,t){
  // Actual nearest sample inside a single valid run. Never hold through the finish.
  for(const run of row.speed){
    if(t<run[0][0])break;
    if(t>run[run.length-1][0])continue;
    const i=trackIndex(run,t);
    return i&&t-run[i-1][0]<=run[i][0]-t?run[i-1][1]:run[i][1];
  }
  return null;
}
function historyChart(rows){
  const lap=rows[historyRow],other=rows.find(r=>r!==lap),end=Math.max(...rows.map(r=>r.duration_ms));
  const x=t=>52+555*t/end,y=v=>308-1.63*(v-40),cx=x(historyCursor);
  label('SPEED   /   km/h',23,74,15);label('LAP '+pad2(lap.lap),208,74,16,blue);
  number(lapTime(lap.duration_ms),354,74,24,148);
  label('CURSOR',615,65,12,muted,'right');number(lapTime(historyCursor),545,91,24,144);
  for(let v=40;v<=140;v+=25){line(52,y(v),607,y(v),rule);label(v,42,y(v),13,muted,'right')}
  for(let t=0;t<end;t+=15000){line(x(t),145,x(t),308,dark);label(t/1000+'s',x(t),325,13,muted,'center')}
  label(fixed(end/1000,2)+'s',608,325,13,muted,'right');
  line(cx,139,cx,314,paper,1.5);
  for(const [row,c,dx,dash] of [[other,amber,224,[6,4]],[lap,blue,23,[]]]){
    if(!row)continue;
    const speed=historySpeed(row,historyCursor);
    g.save();g.setLineDash(dash);g.beginPath();
    for(const run of row.speed){
      g.moveTo(x(run[0][0]),y(run[0][1]));
      for(let i=1;i<run.length;i++)g.lineTo(x(run[i][0]),y(run[i][1]));
    }
    g.strokeStyle=c;g.lineWidth=2.5;g.stroke();line(dx,112,dx+30,112,c,3);g.restore();
    label('LAP '+pad2(row.lap)+'   '+fixed(speed,1),dx+40,113,17,c);
    if(speed!=null){arc(cx,y(speed),5,ink,5);arc(cx,y(speed),5,c,3)}
  }
  line(20,344,620,344);
  for(const [i,k] of ['min','avg','max'].entries()){
    const mid=115+204*i;
    label(k.toUpperCase(),mid,364,14,muted,'center');
    number(fixed(lap.stats_kmh[k],1),mid-(other?46:0),395,25,83,blue);
    if(other)number(fixed(other.stats_kmh[k],1),mid+46,395,25,83,amber);
  }
}
function lapTelemetry(f){
  for(const [x,w,key,name,unit,h] of [[24,190,'speed_kmh','SPEED','km/h',73],[247,228,'rpm','ENGINE','rpm',73],[505,106,'gear','GEAR','',73]]){
    metric(x,81,w,name,fixed(f[key]),unit,key==='gear'?accent:paper,h);
  }
  line(231,71,231,179);line(490,71,490,179);
  label('THROTTLE',25,223,15);bar(140,212,383,f.throttle_pct==null?null:clamp(f.throttle_pct/100,0,1),accent,40,22);
  label(fixed(f.throttle_pct)+' %',615,224,20,paper,'right');line(22,264,618,264);
  for(const [x,key,name] of [[24,'coolant_c','COOLANT'],[228,'oil_c','OIL'],[432,'intake_c','INTAKE']]){
    metric(x,295,180,name,fixed(f[key],1),'°C',paper,46);
    trace(key,x,369,180,39,-10,130,accent);
  }
}
function gearTrace(f){
  const values=streams[CIRCUIT].gear,span=240;
  const x=i=>612+(i-index)*550/span,y=v=>376-(v-1)*29;
  label('GEAR',28,78,15);number(f.gear,96,151,95,131,accent);
  metric(202,84,211,'ENGINE',fixed(f.rpm),'rpm',paper,62);
  metric(453,84,158,'SPEED',fixed(f.speed_kmh),'km/h',paper,62);
  for(let n=1;n<=6;n++){
    label(n,30,y(n),15,f.gear===n?accent:muted);line(60,y(n),614,y(n),dark);
  }
  for(let i=Math.max(1,index-span+1);i<=index;i++){
    const prev=values[i-1],now=values[i];
    if(prev==null||now==null)continue;
    line(x(i-1),y(prev),x(i),y(prev),accent,4);
    if(prev!==now){line(x(i),y(prev),x(i),y(now),accent,2);rect(x(i)-3,y(now)-3,6,6,paper)}
  }
  if(f.gear!=null)arc(612,y(f.gear),6,paper,3);
  label('−24 s',59,405,14);label('−12 s',337,405,14,muted,'center');label('NOW',612,405,14,muted,'right');
}
function receiver(f){
  const ok=f.fix>=2,color=ok?good:amber;
  label('AUX RECEIVER   /   SYNTHETIC',23,74,15,blue);
  label('NOT TIMING GPS',615,74,15,muted,'right');
  label(f.fix==null?'OFFLINE':ok?f.fix+'D FIX':'NO FIX',22,145,46,color,'left',195);
  metric(251,107,152,'SATELLITES',fixed(f.satellites),'SV',paper,59);
  metric(451,107,160,'ACCURACY',ok?fixed(f.accuracy_m,2):'--','m',paper,59);
  line(22,217,618,217);
  label('SIGNAL HISTORY',24,249,14);label('LAST 12 s',615,249,14,muted,'right');
  trace('satellites',24,272,593,69,0,24,paper);
  const fixes=streams[CIRCUIT].fix;
  for(let i=Math.max(0,index-119);i<=index;i++){
    const v=fixes[i];rect(24+(119-index+i)*4.94,352,5,12,v==null?rule:v>=2?good:amber);
  }
  for(const [x,name,c] of [[24,'FIX',good],[149,'NO FIX',amber],[297,'OFFLINE',rule],[455,'SATELLITES',paper]]){
    rect(x,395,14,7,c);label(name,x+23,399,14);
  }
}
function trackPanel(f,page){
  if(page===4){trackMap(f);return}
  if(page===6){forces(f);return}
  if(page===7){lapTelemetry(f);return}
  if(page===9){gearTrace(f);return}
  if(page===10){receiver(f);return}
  const rows=historyRows(f);
  if(historyDetail())historyChart(rows);else historyList(f,rows);
}
