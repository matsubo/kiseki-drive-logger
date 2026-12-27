// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// HISTORY has its own selection and cursors. Nothing here reads the running replay.
function createArchive({laps,logged,findings}){
  const NS=1e9;
  const names={
    speed_kmh:['Speed','km/h',1],rpm:['Engine','rpm',0],gear:['Gear','step',0],boost_bar:['Boost','bar',2],
    pedal_pct:['Pedal','%',1],throttle_pct:['Throttle','%',1],lon_g:['Longitudinal','g',2],lat_g:['Lateral','g',2],
    combined_g:['Combined','g',2],coolant_c:['Coolant','°C',1],oil_c:['Oil','°C',1],intake_c:['Intake','°C',1]
  };
  const keys=Object.keys(names),presets=[
    ['Performance',['speed_kmh','rpm','gear','boost_bar']],
    ['Acceleration',['speed_kmh','pedal_pct','lon_g','boost_bar']],
    ['Cornering',['speed_kmh','lat_g','lon_g','combined_g']],
    ['Engine',['coolant_c','oil_c','intake_c','boost_bar']],['Custom']
  ];
  const colors=[blue,amber,good,'#ff87ac'],symbols=['○','△','□','◇'];
  const wrap=(n,length)=>(n+length)%length;
  const fmt=(key,v)=>fixed(v,names[key][2]);
  const time=t=>t==null?'--':lapTime(Math.round(t/1e6));
  const lapId=lap=>pad2(lap.number);
  const length=lap=>lap.progress.at(-1).at(-1)[1];
  let primary=0,menu=null,saved=null;
  let view={preset:0,channels:presets[0][1],focus:0,cursor:Math.floor(laps[0].duration_ns/NS/2)*NS};

  // Same segment rules as the report: interpolate the projected clock only.
  function inside(run,x,axis,key){
    let lo=0,hi=run.length-1;
    while(lo<hi){const i=(lo+hi)>>1;if(run[i][axis]<x)lo=i+1;else hi=i}
    const a=run[lo-1],b=run[lo],y=1-axis;
    if(x===b[axis])return b[y];
    if(key)return key==='gear'||x-a[0]<=b[0]-x?a[1]:b[1];
    return a[y]+(b[y]-a[y])*(x-a[axis])/(b[axis]-a[axis]);
  }
  function lookup(runs,x,axis=0,key=null){
    if(x==null)return null;
    for(const run of runs){
      if(x<run[0][axis])break;
      if(x<=run.at(-1)[axis])return inside(run,x,axis,key);
    }
    return null;
  }
  function cursorTime(lap){
    if(!saved)return view.cursor<=lap.duration_ns?view.cursor:null;
    const t=lookup(lap.progress,view.cursor,1);
    return t==null?null:Math.round(t);
  }
  function timeMode(){if(saved){view=saved;saved=null}}
  function choose(preset,channels){
    const key=view.channels[view.focus];
    view={...view,preset,channels,focus:Math.max(0,channels.indexOf(key))};menu=null;
  }
  function menuAction(a,move){
    const {row,draft}=menu;
    if(a==='cancel'){menu=null;return}
    if(move){menu.row=wrap(row+move,draft?keys.length+1:presets.length);return}
    if(draft&&row<keys.length&&(a==='left'||a==='right'))menu.row=(row+6)%12;
    if(a!=='accept')return;
    if(!draft){
      if(presets[row][1])choose(row,presets[row][1]);
      else menu={row:0,draft:view.channels.slice()};
    }else if(row===keys.length)choose(presets.length-1,draft);
    else{
      const i=draft.indexOf(keys[row]);
      if(i>=0&&draft.length>1)draft.splice(i,1);
      if(i<0&&draft.length<4)draft.push(keys[row]);
    }
  }
  // Only resolve links against the two laps in THIS archive and calculation revision.
  function matches(lap,span,bounds){
    if(!span||lap.number!==span.lap||lap.duration_ns!==span.lap_duration_ns)return false;
    const {start_ns:a,end_ns:b,minimum_ns:t}=span;
    if(!(0<=a&&a<=t&&t<=b&&a<b&&b<=lap.duration_ns))return false;
    const sameGate=(m,ns)=>{const v=lookup(lap.progress,m,1);return v!=null&&Math.abs(v-ns)<=.51};
    return sameGate(bounds[0],a)&&sameGate(bounds[1],b)&&
      lap.channels.speed_kmh.runs.some(run=>run[0][0]<=a&&run.at(-1)[0]>=b&&
        run.some(([x,v])=>x===t&&v===span.minimum_kmh));
  }
  const reports=findings.filter(row=>{
    const i=laps.findIndex(lap=>lap.number===row.selected?.lap),s=row.sector;
    return i>=0&&row.revision===1&&row.channel==='speed_kmh'&&[1,2,3].includes(s)&&
      row.bounds_m?.[0]===(s-1)*600&&row.bounds_m[1]===s*600&&
      matches(laps[i],row.selected,row.bounds_m)&&matches(laps[1-i],row.reference,row.bounds_m);
  });
  let finding=0,link=null;
  function openLink(row){
    link={row,primary,view,saved};
    primary=laps.findIndex(lap=>lap.number===row.selected.lap);
    saved=null;view={preset:presets.length-1,channels:[row.channel],focus:0,cursor:row.selected.minimum_ns};
    selected[HISTORY]=1;
  }
  function leaveLink(){
    ({primary,view,saved}=link);link=null;
  }
  function reportPanel(){
    label('LOCAL CALCULATION   /   NOT AI',21,73,17,accent);
    label(reports.length===6?'SYNTHETIC PAIR':(6-reports.length)+' UNKNOWN',617,73,14,muted,'right');
    line(20,94,620,94);
    if(!reports.length){
      label('NO COMPARABLE SECTORS',320,213,23,paper,'center');
      label('Missing timing or continuous speed evidence',320,248,16,muted,'center');return;
    }
    const columns=[53,121,217,334,450,565];
    ['LAP','SECTOR','TIME / s','REF / s','Δ / s','MIN km/h'].forEach((s,i)=>label(s,columns[i],114,13,muted,'center'));
    reports.forEach((row,i)=>{
      const y=143+32*i,on=i===finding,p=row.selected,q=row.reference,d=row.delta_ms;
      if(on){rect(18,y-15,604,30,dark);rect(18,y-15,4,30,accent)}
      const values=[pad2(p.lap),'S'+row.sector,fixed(p.duration_ms/1000,3),
                    fixed(q.duration_ms/1000,3),delta(d),fixed(p.minimum_kmh,1)];
      values.forEach((s,j)=>label(s,columns[j],y,17,j===4?deltaColor(d):on?paper:muted,'center',j<2?62:100));
    });
    const row=reports[finding];
    line(20,327,620,327);label('S'+row.sector+'   /   OBSERVED MIN SPEED',21,350,15,accent);
    label('km/h   ·   LAP TIME',618,350,14,muted,'right');
    for(const [i,p] of [row.selected,row.reference].entries()){
      const x=21+i*302;
      label('L'+pad2(p.lap),x,390,17,i?muted:accent);
      number(fixed(p.minimum_kmh,1),x+91,389,27,89);
      label('@ '+time(p.minimum_ns),x+155,390,16,paper);
    }
  }
  function archiveAction(a,page){
    const move=a==='forward'?-1:a==='back'?1:0;
    if(menu){menuAction(a,move);return true}
    if(link&&(page!==1||['prev','next','mode','prevMode','list'].includes(a)))leaveLink();
    if(page===2){
      if(move&&reports.length)finding=wrap(finding+move,reports.length);
      else if(a==='accept'&&reports.length)openLink(reports[finding]);
      else return false;
      return true;
    }
    if(link&&a==='cancel'){leaveLink();selected[HISTORY]=2;return true}
    if(page===0){
      if(move){timeMode();primary=1-primary;view.cursor=Math.min(view.cursor,laps[primary].duration_ns)}
      else if(a==='accept')selected[HISTORY]=1;
      else return false;
    }else if(a==='cancel')selected[HISTORY]=0;
    else if(a==='accept')menu={row:view.preset};
    else if(a==='scan'){
      if(saved)timeMode();
      else{
        const metres=lookup(laps[primary].progress,view.cursor);
        if(metres!=null){saved=view;view={...view,cursor:metres}}
      }
    }else if(move){
      if(view.channels.length===1)choose(view.preset,[keys[wrap(keys.indexOf(view.channels[0])+move,keys.length)]]);
      else view.focus=wrap(view.focus+move,view.channels.length);
    }else if(['left','right','seekBack','seekForward'].includes(a)){
      const fast=a==='seekBack'||a==='seekForward',dir=a==='left'||a==='seekBack'?-1:1;
      const step=saved?(fast?100:1):(fast?5*NS:NS/10);
      view.cursor=clamp(view.cursor+dir*step,0,saved?length(laps[primary]):laps[primary].duration_ns);
    }else return false;
    return true;
  }
  function archiveHints(page){
    if(page===2)return reports.length?[
      ['next','Z C','L2 R2','PAGE'],['back','↑ ↓','D-PAD','SELECT'],['accept','ENTER','A','EVIDENCE'],['list','TAB','SELECT','LIST']
    ]:[['prev','Z','L2','BACK'],['list','TAB','SELECT','LIST']];
    const updown=['back','↑ ↓','D-PAD',menu?'SELECT':page?'FOCUS':'LAP'];
    if(menu)return [updown,['accept','ENTER','A',!menu.draft?'OPEN':menu.row===keys.length?'APPLY':'TOGGLE'],['cancel','ESC','B','CANCEL']];
    if(!page)return [['mode','Q E','L1 R1','MODE'],updown,['accept','ENTER','A','COMPARE'],
      ...(workbench?[['scan','X','X','LIBRARY']]:[]),['list','TAB','SELECT','LIST']];
    return [updown,['right','← → [ ]','R-STICK','SEEK'],['accept','ENTER','A','SET'],['scan','X','X',saved?'TIME':'DIST'],['cancel','ESC','B','BACK']];
  }

  function sessions(){
    label(workbench?.opened()??(logged?'LOGGED DEMO':'DEMO ARCHIVE'),22,76,19,accent,'left',360);
    label('CLOSED   /   '+fixed(length(laps[0])/1000,3)+' km',616,76,16,paper,'right');
    line(20,100,620,100);
    for(const [x,s] of [[56,'LAP'],[195,'LAP TIME'],[453,'SPEED TRACE'],[586,'AVG']])label(s,x,122,13,muted,'center');
    const scale=ranges(['speed_kmh'])['km/h'];
    for(let i=0;i<2;i++){
      const lap=laps[i],on=primary===i,y=269-i*85,c=on?accent:muted;
      if(on){rect(18,y-37,604,74,dark);slash(16,y-37,5,74,6,c)}
      number(lapId(lap),57,y,32,45,c);number(time(lap.duration_ns),195,y,36,186,on?paper:muted);
      const speed=lap.channels.speed_kmh;
      traceRuns(lap,'speed_kmh',false,t=>316+208*t/lap.duration_ns,v=>y+27-54*(v-scale[0])/(scale[1]-scale[0]),c,2);
      label(fixed(speed.stats.average,1),586,y-6,21,paper,'center');label('km/h',586,y+17,13,muted,'center');
    }
    line(20,323,620,323);
    const lap=laps[primary],ref=laps[1-primary],d=(lap.duration_ns-ref.duration_ns)/1e6;
    label('LAP '+lapId(lap)+'   /   vs   '+lapId(ref),23,350,16,accent);
    label('FINISH DELTA   /   s',23,389,15);number(delta(d),507,370,50,205,deltaColor(d));
  }
  function options(){
    const {row,draft}=menu;
    label(draft?'CUSTOM CHANNELS':'DISPLAY PRESET',22,74,18,paper);
    label(draft?draft.length+' / 4':'VIEW ONLY',615,74,15,accent,'right');line(20,98,620,98);
    if(!draft){
      presets.forEach(([name,channels],i)=>{
        const y=132+62*i,on=i===row;
        if(on)slash(16,y-25,595,50,9,accent);
        label(name,36,y,19,on?ink:paper);
        label(channels?channels.map(k=>names[k][0]).join('   ·   '):'Choose 1–4 channels',216,y,15,on?ink:muted,'left',382);
      });
    }else{
      keys.forEach((k,i)=>{
        const x=21+304*Math.floor(i/6),y=126+i%6*43,on=i===row,n=draft.indexOf(k);
        const locked=n<0?draft.length===4:draft.length===1;
        if(on)rect(x,y-19,293,38,dark);
        if(on)rect(x,y-19,4,38,accent);
        label(n<0?'–':symbols[n],x+23,y,22,n<0?muted:colors[n],'center');
        label(names[k][0],x+45,y,17,locked&&!on?muted:paper);
        label(names[k][1],x+273,y,15,muted,'right');
      });
      const done=row===keys.length;
      rect(21,372,597,38,done?accent:dark);label('DONE',320,391,17,done?ink:accent,'center');
    }
  }

  // Every value sharing a unit uses one fixed scale, independent of cursor and focus.
  function ranges(channels){
    const units={};
    for(const k of channels){
      const values=units[names[k][1]]??=[];
      for(const lap of laps){
        const s=lap.channels[k].stats;
        if(s.minimum!=null)values.push(s.minimum,s.maximum);
      }
    }
    for(const [u,values] of Object.entries(units)){
      if(!values.length){units[u]=[0,1];continue}
      const lo=Math.min(...values),hi=Math.max(...values),pad=(hi-lo)*.08||1;
      units[u]=u==='%'&&lo>=0&&hi<=100?[0,100]:[lo-pad,hi+pad];
    }
    return units;
  }
  function traceRuns(lap,key,spatial,x,y,c,width,dashed=false){
    g.save();g.strokeStyle=c;g.lineWidth=width;g.lineJoin='round';g.lineCap='round';
    if(dashed)g.setLineDash([5,5]);
    g.beginPath();let segment=0;
    for(const run of lap.channels[key].runs){
      let prior=-1,lastY;
      for(const [t,v] of run){
        let s=t;
        if(spatial){
          while(segment<lap.progress.length&&t>lap.progress[segment].at(-1)[0])segment++;
          if(segment===lap.progress.length||t<lap.progress[segment][0][0])continue;
          s=inside(lap.progress[segment],t,0);
        }
        const px=x(s),py=y(v);
        if(prior!==segment){g.moveTo(px,py);if(run.length===1)rect(px-2,py-2,4,4,c)}
        else{if(key==='gear')g.lineTo(px,lastY);g.lineTo(px,py)}
        prior=segment;lastY=py;
      }
    }
    g.stroke();g.restore();
  }
  function marker(i,x,y){
    g.save();g.translate(x,y);g.lineWidth=2;g.strokeStyle=colors[i];g.fillStyle=ink;g.beginPath();
    if(i===0)g.arc(0,0,4.5,0,2*pi);
    else if(i===1){g.moveTo(0,-6);g.lineTo(5,4);g.lineTo(-5,4);g.closePath()}
    else{if(i===3)g.rotate(pi/4);g.rect(-4,-4,8,8)}
    g.fill();g.stroke();g.restore();
  }
  function comparison(){
    const lap=laps[primary],other=laps[1-primary],{channels,focus,cursor}=view;
    const key=channels[focus],unit=names[key][1],color=colors[focus];
    const t=cursorTime(lap),r=cursorTime(other),ref=lookup(other.channels[key].runs,r,0,key);
    const limit=saved?length(lap):lap.duration_ns,scales=ranges(channels),[lo,hi]=scales[unit];
    const bottom=222+(4-channels.length)*31,x=s=>62+555*s/limit;
    const axis=k=>{const [a,b]=scales[names[k][1]];return v=>bottom-(v-a)*(bottom-94)/(b-a)};
    const y=axis(key),cx=x(cursor);
    label((logged?'LOG':'DEMO')+'  '+lapId(lap),16,68,15,accent);
    label(time(t),102,68,19,paper);
    g.save();g.setLineDash([5,4]);line(218,68,247,68,paper,2);g.restore();
    label((key==='pedal_pct'?'GUIDE ':'LAP ')+lapId(other),257,68,14,muted);
    label(saved?time(r):fmt(key,ref)+' '+unit,337,68,17,paper,'left',110);
    if(saved){
      const d=t==null||r==null?null:(t-r)/1e6;
      label(fixed(cursor,1)+' m',537,68,14,muted,'right');label(delta(d),623,68,17,deltaColor(d),'right');
    }else label(link?'SECTOR '+link.row.sector+'   /   TIME':'TIME   /   '+presets[view.preset][0].toUpperCase(),621,68,14,accent,'right',167);
    rect(62,94,555,bottom-94,'#101921');
    if(link){
      const {row}=link,span=row.selected;
      const [a,b]=saved?row.bounds_m:[span.start_ns,span.end_ns];
      rect(x(a),94,x(b)-x(a),bottom-94,'#322943');rect(x(a),90,x(b)-x(a),4,accent);
    }
    for(let i=0;i<=6;i++){
      const s=limit*i/6;line(x(s),94,x(s),bottom,dark);
      label(saved?fixed(s)+' m':fixed(s/NS,1)+' s',x(s),bottom+16,13,muted,i===0?'left':i===6?'right':'center');
    }
    const ticks=[];
    if(key==='gear'){
      const start=Math.ceil(lo),step=Math.max(1,Math.ceil((Math.floor(hi)-start)/4));
      for(let i=0;i<=4&&start+i*step<=hi;i++)ticks.push(start+i*step);
    }else for(let i=0;i<=4;i++)ticks.push(lo+i*(hi-lo)/4);
    for(const v of ticks){line(62,y(v),617,y(v),rule);label(fmt(key,v),53,y(v),13,color,'right',47)}
    g.save();g.beginPath();g.rect(62,91,555,bottom-88);g.clip();
    channels.forEach((k,i)=>{if(i!==focus)traceRuns(lap,k,saved,x,axis(k),colors[i],1.4)});
    traceRuns(other,key,saved,x,y,paper,1.9,true);traceRuns(lap,key,saved,x,y,color,2.7);g.restore();
    line(cx,88,cx,bottom+4,paper,1.4);rect(cx-3,87,6,5,paper);
    const cols=[286,394,497,607];
    label('CHANNEL   /   UNIT',45,bottom+40,13);['CURSOR','MIN','AVG','MAX'].forEach((s,i)=>label(s,cols[i],bottom+40,13,muted,'right'));
    channels.forEach((k,i)=>{
      const {runs,stats}=lap.channels[k],v=lookup(runs,t,0,k),on=i===focus,yy=bottom+64+i*31;
      if(on){rect(14,yy-14,611,29,dark);rect(14,yy-14,3,29,colors[i])}
      if(v!=null)marker(i,cx,axis(k)(v));
      marker(i,31,yy);label(names[k][0],46,yy,16,on?paper:muted,'left',108);label(names[k][1],194,yy,14,muted,'right');
      [v,stats.minimum,stats.average,stats.maximum].forEach((n,j)=>label(fmt(k,n),cols[j],yy,17,j===0?colors[i]:paper,'right',90));
    });
    const channel=lap.channels[key],stats=channel.stats;
    let note='VALID '+fixed(stats.valid_ns/NS,2)+' s    /    TIME-WEIGHTED AVG';
    if(!channel.runs.length)note='NOT RECORDED';
    else if(lookup(channel.runs,t,0,key)==null)note='GAP   /   NO SAMPLE';
    else if(key==='gear')note=Object.entries(stats.shares).map(([n,p])=>n+' : '+fixed(p*100,1)+'%').join('     ');
    if(link&&key===link.row.channel){
      const p=link.row.selected;
      note='S'+link.row.sector+' MIN   '+fixed(p.minimum_kmh,1)+' km/h   @ '+time(p.minimum_ns);
    }
    label(note,18,410,13,muted,'left',390);
    label(r==null&&!saved?'REFERENCE FINISHED':ref==null?'REFERENCE GAP':saved?'DISTANCE   /   Δ s':'[ ]   ±5 s',620,410,13,accent,'right',205);
  }
  function archivePanel(page){
    if(link&&page!==1)leaveLink();
    if(menu)options();else if(page===0)sessions();else if(page===2)reportPanel();else comparison();
  }
  return {archivePanel,archiveAction,archiveHints};
}
let archiveView=createArchive(data.archive);
