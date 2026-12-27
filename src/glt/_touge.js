// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// The quiet dashed line is the fictional route guide. The solid trace contains
// observations only: recompute up to the cursor so a seek cannot leave old ink.
function routePanels(route){
  const {line:road,length_m:length,grade_window_m:span,frames:series,name}=route;
  const heights=road.map(p=>p[3]);
  const floor=10*Math.floor(Math.min(...heights)/10), ceiling=10*Math.ceil(Math.max(...heights)/10);
  const gradeGuide=[];
  for(let i=1,j=0;i<road.length;i++){
    const [s,,,h]=road[i], target=s-span;
    if(target<0)continue;
    while(road[j+1][0]<=target)j++;
    const [a,,,low]=road[j],[b,,,high]=road[j+1];
    gradeGuide.push([s,100*(h-low-(high-low)*(target-a)/(b-a))/span]);
  }
  const scale=Math.min(352/Math.max(...road.map(p=>p[1])),247/Math.max(...road.map(p=>p[2])));
  const east=x=>42+x*scale,north=y=>355-y*scale;
  const guide=new Path2D();
  for(const [,x,y] of road)guide.lineTo(east(x),north(y));
  const contours=new Path2D();
  for(let i=-5;i<20;i++){
    const h=98+18*i;
    contours.moveTo(18,h+25);
    contours.bezierCurveTo(127,h-85+32*Math.sin(i/2),142,h+60,236,h+14);
    contours.bezierCurveTo(312,h-24,327,h-91+22*Math.cos(i/3),425,h-85);
  }
  function stroke(path,color,width,dashed=false){
    g.save();g.lineJoin='round';g.lineCap='round';g.lineWidth=width;g.strokeStyle=color;
    if(dashed)g.setLineDash([5,6]);
    g.stroke(path);g.restore();
  }
  function observed(xs,ys,X,Y,color,width){
    const path=new Path2D();let start=true;
    for(let i=0;i<=index;i++){
      if(xs[i]==null||ys[i]==null){start=true;continue}
      if(start)path.moveTo(X(xs[i]),Y(ys[i]));else path.lineTo(X(xs[i]),Y(ys[i]));
      start=false;
    }
    stroke(path,color,width);
  }
  function dot(x,y){
    arc(x,y,6,ink,6);arc(x,y,6,paper,3);rect(x-2,y-2,4,4,accent);
  }
  function legend(x,y){
    line(x,y,x+25,y,accent,4);label('OBSERVED',x+34,y,13,paper);
    for(let i=0;i<3;i++)line(x+128+10*i,y,x+133+10*i,y,muted,2);
    label('GUIDE',x+162,y,13);
  }
  function routeMap(f){
    label(name,22,73,18,paper);label(fixed(length/1000,2)+' km',411,73,16,muted,'right');
    g.save();g.beginPath();g.rect(20,93,393,281);g.clip();
    rect(20,93,393,281,'#0d1a1e');stroke(contours,'#1c3539',1.4);
    stroke(guide,ink,12);stroke(guide,rule,6);stroke(guide,muted,2.5,true);
    observed(series.x_m,series.y_m,east,north,accent,5);
    if(f.route_m!=null){
      const i=Math.max(1,road.findIndex(p=>p[0]>=f.route_m));
      const [,x,y]=road[i-1],[,u,v]=road[i];
      g.translate(east(f.x_m),north(f.y_m));g.rotate(Math.atan2(y-v,u-x));
      g.beginPath();g.moveTo(13,0);g.lineTo(-9,9);g.lineTo(-5,0);g.lineTo(-9,-9);g.closePath();
      g.lineWidth=5;g.strokeStyle=ink;g.stroke();g.fillStyle=paper;g.fill();
    }
    g.restore();
    label('N',38,109,13,paper,'center');line(38,122,38,145,muted,2);
    line(33,131,38,121,paper,2);line(43,131,38,121,paper,2);
    const end=399, start=end-100*scale;
    line(start,358,end,358,paper,2);for(const x of [start,end])line(x,352,x,359,paper,2);
    label('100 m',(start+end)/2,341,13,paper,'center');
    legend(23,400);label(f.route_m==null?'NO FIX':'LOCAL GRID',410,400,14,f.route_m==null?amber:muted,'right');
    line(430,63,430,414);
    for(const [i,key,title,unit] of [[0,'route_m','STATION','km'],[1,'observed_m','OBSERVED','km'],
                                    [2,'altitude_m','ELEVATION','m'],[3,'grade_pct','GRADE','%']]){
      const y=78+i*90,v=f[key];
      const value=i<2?fixed(v==null?null:v/1000,3):i===2?fixed(v,1):sign(v,1);
      metric(449,y,167,title,value,unit,i===3&&v<0?blue:i===1||i===3?accent:paper,39);
      if(i<3)line(449,y+74,616,y+74);
    }
  }
  function profile(f,top,bottom,grade=false){
    const left=61,right=615,X=s=>left+(right-left)*s/length;
    const min=grade?-15:floor,max=grade?15:ceiling,Y=v=>bottom-(v-min)*(bottom-top)/(max-min);
    const path=new Path2D();
    if(grade){for(const [s,v] of gradeGuide)path.lineTo(X(s),Y(v))}
    else {
      for(const [s,,,v] of road)path.lineTo(X(s),Y(v));
      const fill=new Path2D(path);fill.lineTo(right,bottom);fill.lineTo(left,bottom);fill.closePath();
      const shade=g.createLinearGradient(0,top,0,bottom);
      shade.addColorStop(0,'#354754');shade.addColorStop(1,'#101a21');g.fillStyle=shade;g.fill(fill);
    }
    for(let s=0;s<length-180;s+=500){
      const x=X(s);line(x,top,x,bottom,dark);label(fixed(s/1000,1),x,bottom+19,13,muted,'center');
    }
    label(fixed(length/1000,2)+' km',right,bottom+19,13,muted,'right');
    for(const v of grade?[10,0,-10]:[max,(max+min)/2,min]){
      line(left,Y(v),right,Y(v),v===0?muted:rule);label(grade?sign(v,0):v,left-10,Y(v),13,muted,'right');
    }
    stroke(path,muted,2,true);
    const key=grade?'grade_pct':'altitude_m';let color=accent;
    if(grade){
      color=g.createLinearGradient(0,top,0,bottom);color.addColorStop(.5,accent);color.addColorStop(.5,blue);
    }
    observed(series.route_m,series[key],X,Y,color,3.5);
    if(f.route_m!=null){
      const x=X(f.route_m);line(x,top-4,x,bottom+3,paper,1.5);
      if(f[key]!=null)dot(x,Y(f[key]));
    }
  }
  function dashboard(f){
    const lost=f.fix!==3;
    label(name,23,76,17,accent);label(lost?'OBD SPEED':'GPS SPEED',293,76,14,lost?amber:muted,'right');
    number(fixed(f.speed_kmh),157,159,111,251);label('km/h',157,238,19,paper,'center');
    slash(308,69,2,172,15,rule);
    metric(355,78,257,'ELEVATION',fixed(f.altitude_m,1),'m',paper,51);
    metric(355,170,257,'GRADE',sign(f.grade_pct,1),'%',f.grade_pct<0?blue:accent,51);
    line(20,263,620,263);legend(24,285);
    label(lost?'NO FIX':fixed(f.route_m/1000,2)+' km  /  '+fixed(length/1000,2)+' km',614,285,15,lost?amber:paper,'right');
    profile(f,312,385);
  }
  function elevation(f){
    metric(24,76,243,'ELEVATION',fixed(f.altitude_m,1),'m',paper,72);
    line(289,64,289,170);
    for(const [i,title,v,c] of [[0,'ASCENT',f.ascent_m,accent],[1,'DESCENT',f.descent_m,blue]]){
      const y=89+i*57;label(title,310,y,15);number(fixed(v,1),500,y,39,145,c);label('m',610,y,17,paper,'right');
    }
    line(20,186,620,186);legend(24,210);
    label(f.route_m==null?'NO FIX':name,615,210,15,f.route_m==null?amber:muted,'right');
    profile(f,241,383);
  }
  function gradient(f){
    const v=f.grade_pct,c=v<0?blue:accent;
    label('GRADE',24,76,16);label('%',306,76,18,paper,'right');
    number(sign(v,1),163,150,99,269,c);
    const x=355,end=588,base=154;
    line(x,base,end,base,rule,2);
    if(v!=null){
      const y=base-v*4.6;
      g.save();g.globalAlpha=.18;g.fillStyle=c;g.beginPath();g.moveTo(x,base);g.lineTo(end,y);g.lineTo(end,base);g.fill();g.restore();
      line(end,base,end,y,muted,2);line(x,base,end,y,c,5);dot(end,y);
    }
    label(v==null?(f.fix===3?'ACQUIRING':'NO FIX'):'RISE   '+sign(v*span/100)+' m',475,73,17,v==null?amber:paper,'center');
    label(span+' m  HORIZONTAL',475,222,14,muted,'center');
    line(20,242,620,242);legend(23,264);label('UPHILL',491,264,14,accent,'right');label('DOWNHILL',615,264,14,blue,'right');
    profile(f,286,384,true);
  }
  function telemetry(f){
    metric(24,77,204,'SPEED',fixed(f.speed_kmh),'km/h',paper,70);
    metric(261,77,210,'ENGINE',fixed(f.rpm),'rpm',accent,70);
    line(494,64,494,176);label('GEAR  /  EST.',563,77,15,muted,'center');number(f.gear,561,131,69,90);
    label('SPEED',23,201,14,paper);label('RPM',102,201,14,accent);
    label(f.fix===3?'GPS + OBD':'OBD ONLY',614,201,14,f.fix===3?muted:amber,'right');
    trace('speed_kmh',24,219,590,77,0,80,paper);trace('rpm',24,219,590,77,0,6000,accent);
    for(const [i,title,key] of [[0,'BOOST','boost_bar'],[1,'COOLANT','coolant_c'],[2,'OIL','oil_c'],[3,'INTAKE','intake_c']]){
      const x=22+i*154;if(i)line(x-11,325,x-11,406);
      metric(x,338,132,title,i?fixed(f[key]):sign(f[key]),i?'°C':'bar',paper,42);
    }
  }
  return [dashboard,routeMap,elevation,gradient,forces,telemetry,gps];
}

const routes=(()=>{
  const guides=data.routes.map(route=>{
    const path=new Path2D(), h=route.line.map(p=>p[3]), low=Math.min(...h), high=Math.max(...h);
    for(const [s,,,z] of route.line)path.lineTo(180*s/route.length_m,48*(high-z)/(high-low));
    return {path,low,high};
  });
  function panel(choice,active,confirming){
    label(confirming?'CONFIRM ROUTE':'REGISTERED ROUTES',23,76,16,accent);
    label('SYNTHETIC   /   NO TIMING',616,76,15,muted,'right');
    data.routes.forEach(({name,length_m},i)=>{
      const {path,low,high}=guides[i], y=103+i*117, focus=i===choice;
      if(focus){rect(22,y,596,108,dark);rect(22,y,5,108,accent)}
      else line(22,y+108,618,y+108);
      label(name,42,y+34,23,focus?paper:muted);
      if(active===i)label('ACTIVE',293,y+34,15,good);
      label(`${fixed(length_m/1000,2)} km    /    ${fixed(low)} – ${fixed(high)} m`,42,y+76,17,focus?accent:muted);
      g.save();g.translate(415,y+31);g.strokeStyle=focus?accent:muted;g.lineWidth=3;g.stroke(path);g.restore();
    });
    label(confirming?'Open '+data.routes[choice].name+'?':'Fictional elevation profiles',24,362,21,paper);
    label('Changing route resets the replay. No lap, PB or competition.',24,398,16);
  }
  let panels=routePanels(data.routes[0]);
  const pick=profilePicker(TOUGE,data.routes,panel,i=>{
    panels=routePanels(data.routes[i]);return data.routes[i].frames;
  });
  return {...pick,show:(f,page)=>panels[page](f)};
})();
