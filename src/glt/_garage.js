// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Only the launcher saves preferences. Connections and input remain simulated.
const garage=(()=>{
  const devices=[
    {name:'RaceBox Micro',role:'gps',paired:true,linked:true},
    {name:'OBDLink MX+',role:'obd',paired:true,linked:true},
    {name:'GPS Mini',role:'gps'},
    {name:'OBD Sport',role:'obd'},
    {name:'OBD Bench',role:'obd',noEcu:true}
  ];
  const roles=['gps','obd'], alarmKeys=Object.keys(data.limits);
  const unitKeys=Object.keys(data.units),rateKeys=Object.keys(data.rates);
  const fieldCount=(m,p)=>m===DEVICES?roles.length:[1,1,alarmKeys.length*3,unitKeys.length,rateKeys.length][p];
  const locked=(m,p)=>m===SETTINGS&&(p===1||p===2)&&!config.confirmed;
  const defaults={...data.defaults,confirmed:true,gps:0,obd:1};
  let config=defaults,revision=null,pending='',failure='',savedStatus='';
  let radio=true, scanned=false, row=0, field=0, draft=null, discard=false;
  const source=i=>devices[i]; // -1 means disabled, not an automatic fallback.
  const active=i=>source(i)?.linked&&!source(i).noEcu;
  // All simulated receivers share one signal. Break ties by registration
  // order, never by claiming a hardware quality difference we cannot measure.
  function assigned(c,role){
    if(!c['auto_'+role])return c[role];
    return devices.findIndex((d,i)=>d.role===role&&active(i));
  }
  const sample=()=>Math.floor(clocks[STREET]/step);
  const transport=d=>!radio?'--':d.linked?'CONNECTED':d.paired?'PAIRED':'DETECTED';
  function stream(d){
    if(!d?.linked)return 'OFFLINE';
    if(d.noEcu)return 'NO ECU';
    return d.role==='gps'&&data.street.fix[sample()]<2?'NO FIX':'READY';
  }
  // Evaluate continuous hold and hysteresis from time zero, not from the last
  // displayed frame. Seeking back and forth then sees the same alert every time.
  function warnings(series){
    const alerts=Array(series.speed_kmh.length).fill(null);
    for(const kind of alarmKeys){
      const [trigger,clear,hold]=config[kind], low=kind==='voltage';
      const samples=low?series.volts:kind==='boost'?series.boost_bar:series[kind+'_c'];
      const message=low?'VOLTAGE LOW':kind==='boost'?'BOOST HIGH':kind.toUpperCase()+' HOT';
      const scale=low?10:kind==='boost'?100:1;
      let since=null, alert=false;
      for(let i=0;i<samples.length;i++){
        const v=samples[i]*scale;
        if(samples[i]==null||(low?v>=clear:v<=clear)){since=null;alert=false}
        else if(low?v<trigger:v>trigger){since??=i;alert=(i-since)*step>=hold}
        else if(!alert)since=null;
        if(alert&&!alerts[i])alerts[i]=message;
      }
    }
    return alerts;
  }
  function applyProfile(){
    const gps=active(assigned(config,'gps')), obd=active(assigned(config,'obd'));
    let profile=gps?(obd?'both':'gps'):(obd?'obd':'off');
    if(obd&&!config.confirmed)profile+='_unknown';
    const series={...data.street};
    for(const [key,ref] of Object.entries(data.profiles[profile]))series[key]=data.changes[ref];
    if(obd&&config.confirmed){
      series.shift_rpm=series.shift_rpm.map(value=>value==null?null:config.shift);
      series.warning=warnings(series);
    }
    streams[STREET]=series;
  }
  function state(){
    return {...config,radio,paired:devices.flatMap((d,i)=>d.paired?[i]:[])};
  }
  function apply(next,restore){
    const {paired,radio:on,...preferences}=next;
    config={...defaults,...preferences};radio=on;
    units=streetUnits(config);
    canvas.style.filter=config.brightness==='Night'?'brightness(.68)':'';
    devices.forEach((d,i)=>{
      d.paired=paired.includes(i);
      if(restore||!radio)d.linked=false;
    });
    if(restore){scanned=false;row=0}
    applyProfile();
  }
  async function exchange(next){
    pending=next?'SAVING':'LOADING';failure='';savedStatus='';
    try{
      const result=await workbench.request(next?{action:'save',revision,config:next}:{action:'settings'});
      revision=result.revision;
      if(result.config)apply(result.config,!next);
      else if(!next&&revision==='0'){
        apply({...defaults,radio:true,paired:[0,1]},true);
        devices[0].linked=devices[1].linked=true;
        applyProfile();
      }
      savedStatus=next?'SAVED':result.config?'RESTORED':'DEMO DEFAULTS';
    }catch(error){
      failure=workbench.message(error);
      savedStatus=next?'NOT SAVED':'LOAD FAILED';
      if(revision===null){
        for(const device of devices)device.linked=false;
        applyProfile();
      }
    }finally{pending='';controls();draw()}
  }
  function commit(next){
    if(workbench)exchange(next);else apply(next,false);
  }
  function rows(){return devices.filter(d=>d.paired||scanned)}
  function radioAction(a){
    if(a==='scan'&&radio){
      scanned=true;
      const found=devices.findIndex(d=>!d.paired);
      row=found===-1?-1:found+1; // -1 is the non-actionable scan result, never the radio switch.
      return true;
    }
    const list=rows();
    if(a==='forward'||a==='back'){
      if(row===-1)row=a==='forward'?list.length:0;
      else if(radio)row=(row+(a==='forward'?list.length:1))%(list.length+1);
      return true;
    }
    if(a!=='accept')return false;
    if(row===-1)return true;
    if(row===0){
      scanned=false;commit({...state(),radio:!radio});
    }else{
      const d=list[row-1];
      if(!d.paired){
        const next=state();next.paired.push(devices.indexOf(d));next.paired.sort((a,b)=>a-b);commit(next);
      }else{
        d.linked=!d.linked;applyProfile();
      }
    }
    return true;
  }
  function adjust(m,p,dir){
    if(m===DEVICES){
      const role=roles[field], auto='auto_'+role, options=[-1,'auto'];
      devices.forEach((d,i)=>{if(d.role===role&&d.paired)options.push(i)});
      const current=draft[auto]?'auto':draft[role];
      const next=options[(options.indexOf(current)+dir+options.length)%options.length];
      draft[auto]=next==='auto';
      if(!draft[auto])draft[role]=next;
    }else if(p===0)draft.confirmed=!draft.confirmed;
    else if(p===1)draft.shift=clamp(draft.shift+100*dir,1000,8000);
    else if(p===2){
      const kind=alarmKeys[Math.floor(field/3)], a=draft[kind], [min,max]=data.limits[kind];
      const j=field%3;
      if(j===2)a[j]=clamp(a[j]+500*dir,0,10000);
      else if(j===(kind==='voltage'?0:1))a[j]=clamp(a[j]+dir,min,a[1-j]-1);
      else a[j]=clamp(a[j]+dir,a[1-j]+1,max);
    }else{
      const key=(p===3?unitKeys:rateKeys)[field], choices=(p===3?data.units:data.rates)[key];
      draft[key]=choices[(choices.indexOf(draft[key])+dir+choices.length)%choices.length];
    }
  }
  function editing(a,m,p){
    if(discard){
      if(a==='accept'){draft=null;discard=false}
      if(a==='cancel')discard=false;
    }else if(a==='accept'){
      const next=draft;draft=null;
      if(JSON.stringify(config)!==JSON.stringify(next))commit({...state(),...next});
    }else if(a==='cancel'){
      if(JSON.stringify(config)===JSON.stringify(draft))draft=null;
      else discard=true;
    }else if(a==='forward'||a==='back'){
      const n=fieldCount(m,p);
      field=(field+(a==='forward'?-1:1)+n)%n;
    }else if(a==='left'||a==='right')adjust(m,p,a==='left'?-1:1);
    // Shoulder keys, navigator and playback cannot bypass the draft or dialog.
    return true;
  }
  function action(a,m,p){
    if(pending)return true;
    if(failure){
      if(a==='scan'){exchange();return true}
      return a==='accept';
    }
    if(draft)return editing(a,m,p);
    if(m===DEVICES&&p===1)return radioAction(a);
    if(a!=='accept')return false;
    if(m===DEVICES&&p===0){selected[DEVICES]=1;return true}
    if(m===DEVICES&&p!==5){selected[m]=p===6?1:5;return true}
    if(locked(m,p))return true;
    draft={...config};field=0;
    if(m===SETTINGS&&p===2)for(const key of alarmKeys)draft[key]=[...config[key]];
    return true;
  }
  function hints(m,p){
    if(pending)return [];
    if(failure)return [['scan','X','X','RELOAD'],['cancel','ESC','B','RETURN']];
    const accept=s=>['accept','ENTER','A',s], cancel=s=>['cancel','ESC','B',s];
    if(discard)return [accept('DISCARD'),cancel('KEEP EDITING')];
    if(draft){
      const result=[['right','← →','← →','VALUE'],accept('APPLY'),cancel('CANCEL')];
      if(fieldCount(m,p)>1)result.unshift(['back','↑ ↓','↑ ↓','FIELD']);
      return result;
    }
    const page=['next','← →','L2 R2','PAGE'];
    if(m===DEVICES&&p===1){
      if(!radio)return [page,accept('TURN ON'),cancel('RETURN')];
      const buttons=[page,['back','↑ ↓','↑ ↓','ROW'],['scan','X','X','SCAN']];
      if(row===-1)return buttons;
      const d=rows()[row-1], op=!d?'TURN OFF':!d.paired?'PAIR':d.linked?'DISCONNECT':'CONNECT';
      return [...buttons,accept(op)];
    }
    const nav=[['mode','Q E','L1 R1','MODE'],page];
    if(m===DEVICES&&p!==5)nav.push(accept(p===0||p===6?'RADIO':'SOURCES'));
    else if(!locked(m,p))nav.push(accept('EDIT'));
    return [...nav,cancel('RETURN')];
  }
  function note(s,color=muted){
    line(22,372,618,372);rect(23,389,4,18,color);label(s,38,399,16,color,'left',576);
  }
  function overview(){
    label('STREET   /   SIGNAL PATH',24,79,16,paper);
    label(radio?'BT  ON':'BT  OFF',615,79,16,radio?good:muted,'right');
    label('ASSIGNED SOURCE',24,130,14);label('LINK',340,130,14);label('STREAM',504,130,14);
    roles.forEach((role,i)=>{
      const id=assigned(config,role),d=source(id), y=188+i*100;
      line(24,y-37,616,y-37);
      label(role==='gps'?'GNSS  +  IMU':'ENGINE  /  OBD',24,y-10,14,good);
      label(d?.name??(config['auto_'+role]?'Auto / waiting':'Disabled'),24,y+19,23,paper);
      const connected=d?.linked,ready=stream(d)==='READY';
      line(264,y+6,315,y+6,connected?good:rule,2);arc(264,y+6,5,connected?good:rule,2);
      label(d?(connected?'CONNECTED':'OFFLINE'):'OFF',340,y+6,17,connected?paper:muted);
      label(stream(d),504,y+6,17,ready?good:d?.linked?amber:muted);
    });
    note('Simulated links only. Source changes affect STREET replay, not lap history.');
  }
  function bluetooth(){
    const list=rows();
    if(!row)rect(17,61,605,48,good);
    label('BLUETOOTH',29,86,19,row?paper:ink);label('SIMULATED',192,86,14,row?muted:ink);
    label(radio?'ON':'OFF',602,86,21,row?good:ink,'right');
    label('DEVICE',28,133,13);label('RADIO',247,133,13);label('LINK',359,133,13);label('STREAM',513,133,13);
    list.forEach((d,i)=>{
      const y=169+i*43, focus=row===i+1;
      if(focus)rect(17,y-20,605,40,good);else line(21,y-21,618,y-21,dark);
      label(d.name,28,y,18,focus?ink:paper);label(d.role==='gps'?'BLE':'CLASSIC',247,y,14,focus?ink:muted);
      label(transport(d),359,y,15,focus?ink:d.linked?good:muted);
      label(d.linked?stream(d):'--',513,y,15,focus?ink:d.linked&&stream(d)!=='READY'?amber:muted);
    });
    if(row===-1)note('NO NEW DEVICES    /    All paired. Use ↑ ↓ to select a row.',good);
    else note(!radio?'Radio off. Paired devices are retained; reconnect manually.':!scanned?'Scan to discover nearby demo devices. Nothing pairs automatically.':'Pair, then connect. Choose the active unit in Data Sources.');
  }
  function sources(c){
    label('STREET   /   AUTO  •  FIXED  •  OFF',24,80,16,paper);
    label('SOURCE',212,131,14);label('STREAM',496,131,14);
    roles.forEach((role,i)=>{
      const y=188+i*96,id=assigned(c,role),d=source(id),auto=c['auto_'+role],focus=draft&&field===i;
      if(focus)rect(18,y-32,604,64,good);else line(22,y-32,618,y-32);
      label(i?'OBD':'GPS + IMU',30,y,18,focus?ink:muted);
      label((auto?'AUTO  /  ':'')+(d?.name??(auto?'--':'OFF')),212,y,21,focus?ink:paper,'left',260);
      label(d?stream(d):auto?'WAITING':'DISABLED',496,y,16,focus?ink:stream(d)==='READY'?good:muted);
    });
    note('Auto picks the first usable demo link. Fixed never switches devices.');
  }
  // Inspect a frozen STREET replay at its own cursor. Count only actual
  // eligible samples per half-open rate window, never the UI refresh rate.
  function coverage(samples,rate,fix=false){
    let valid=0,kept=0,previous=-1;
    for(let i=0;i<samples.length;i++){
      if(samples[i]==null||(fix&&samples[i]<2))continue;
      valid++;
      if(rate==='OFF')continue;
      const bucket=rate==='MAX'?i:Math.floor(i*step*rate/1000);
      if(bucket!==previous)kept++;
      previous=bucket;
    }
    const seconds=samples.length*step/1000;
    return {valid,kept,usable:valid/seconds,hz:kept/seconds};
  }
  const targets=c=>[c.gps_hz??1,c.imu_hz??c.gps_hz??1,c.rpm_hz??2,c.temp_hz??.2];
  function instruments(p){
    const i=sample(),s=streams[STREET], role=p===3?'obd':'gps';
    const id=assigned(config,role), d=source(id), ready=active(id);
    const q=p===4&&ready?'READY':stream(d);
    label(d?.name??(config['auto_'+role]?'AUTO  /  WAITING':'DISABLED'),24,78,21,paper);
    label(`${d?transport(d):'--'}   /   ${q}`,615,78,16,q==='READY'?good:amber,'right');
    line(23,103,617,103);
    let readings, signal, slot;
    if(p===2){
      readings=[['SATELLITES',fixed(s.satellites[i]),'SV'],['ACCURACY',fixed(s.accuracy_m[i],2),'m'],
        ['GPS SPEED',s.fix[i]>=2?units.velocity(s.speed_kmh[i]):'--',units.speed]];
      signal=s.fix;slot=0;
    }else if(p===3){
      readings=[['ENGINE',units.rev(s.rpm[i]),units.engine],['COOLANT',units.temp(s.coolant_c[i],1),units.temperature],
        ['ECU VOLTAGE',fixed(s.volts[i],2),'V']];
      signal=s.rpm;slot=2;
    }else{
      const x=s.lat_g[i],y=s.lon_g[i];
      readings=[['LAT +LEFT',sign(x),'g'],['LONG +FWD',sign(y),'g'],
        ['COMBINED',x==null||y==null?'--':fixed(Math.hypot(x,y),2),'g']];
      signal=s.lat_g;slot=1;
    }
    readings.forEach(([key,v,u],j)=>metric(24+203*j,132,184,key,v,u,paper,48));
    line(23,237,617,237);
    const rate=targets(config)[slot], counts=coverage(signal,rate,p===2);
    label(['GPS FIX','RPM','LAT G'][p-2]+'   /   FULL REPLAY',23,267,15,accent);
    label('CURSOR   '+clock(i*step/1000),616,267,15,paper,'right');
    const summary=[['VALID',counts.valid+'/'+signal.length],['USABLE',fixed(counts.usable,2)+' Hz'],
      ['KEEP LIMIT',rate+(typeof rate==='number'?' Hz':'')],['KEPT',String(counts.kept)]];
    summary.forEach(([name,value],j)=>{
      const x=25+153*j;label(name,x,301,13);label(value,x,335,22,paper);
    });
    note('STREET snapshot   /   Simulated input. Kept = preview only, not a recording.');
  }
  function diagnostics(){
    const i=sample(),s=streams[STREET];
    label('READ ONLY   /   STREET',23,78,16,good);
    label('SIMULATED   '+clock(i*step/1000),615,78,15,muted,'right');
    for(const [j,role] of roles.entries()){
      const d=source(assigned(config,role)), y=132+74*j;
      line(22,y-29,618,y-29);
      label(role.toUpperCase(),24,y,16,muted);
      label(d?.name??(config['auto_'+role]?'Auto':'Disabled'),100,y,20,paper);
      label(d?transport(d):'--',330,y,16);
      label(stream(d),613,y,17,stream(d)==='READY'?good:amber,'right');
    }
    line(22,240,618,240);
    const v=s.volts[i], available=source(assigned(config,'obd'));
    label('ECU VOLTAGE',24,272,15);label(fixed(v,2)+' V',614,272,21,paper,'right');
    label('ALERT',24,310,15);
    label(v==null||!config.confirmed?'--':s.warning[i]??'CLEAR',614,310,18,s.warning[i]?amber:paper,'right');
    label('DTC  /  ECU ID  /  FREEZE FRAME',24,346,14);label('NOT RECORDED',614,346,15,muted,'right');
    note(!radio?'Enable the demo radio to restore device controls.':available?.linked&&available.noEcu?
      'NO ECU   /   Link up, no engine stream. Choose another OBD source.':
      'Simulated diagnostics only. No vehicle queries or stored-code changes.');
  }
  function vehicle(c){
    label('STREET   /   VEHICLE PROFILE',24,79,15,muted);
    label(c.confirmed?'ZC33S':'UNKNOWN',20,157,72,draft?amber:paper,'left',375);
    label(c.confirmed?'SWIFT SPORT    /    6 MT':'MEASURED CHANNELS ONLY',25,220,18,muted);
    for(let i=0;i<6;i++){
      const x=442+67*(i>>1),y=i%2?209:109,col=c.confirmed?amber:rule;
      if(!i)line(442,159,576,159,col,5);
      line(x,159,x,y,col,5);rect(x-20,y-18,40,36,col);
      label(c.confirmed?i+1:'–',x,y,21,c.confirmed?ink:muted,'center');
    }
    line(24,267,616,267);
    label('GEAR EST.   /   SHIFT LIGHT   /   ALERTS',25,315,16,paper);
    label(c.confirmed?'ENABLED':'DISABLED',615,315,18,c.confirmed?good:muted,'right');
    note(c.confirmed?(workbench?'Preferences saved locally on Apply. Demo links are never saved.':
      'Demo settings last until this file reloads. Lap history remains unchanged.'):'Vehicle-based estimates and alerts are off. Direct readings remain.');
  }
  function threshold(c){
    label('SHIFT POINT',25,81,16,muted);label(units.engine,612,81,18,paper,'right');
    number(units.rev(c.shift),320,166,112,515,draft?amber:paper);
    revScale({rpm:c.shift-1,shift_rpm:c.shift},280,53);
    note('STREET   /   Red shift indication at or above the selected engine speed.');
  }
  function alerts(c){
    const xs=[260,399,552];
    label('STREET   /   LIMITS',24,80,16,paper);
    ['TRIGGER','CLEAR','HOLD  /  s'].forEach((s,i)=>label(s,xs[i],80,14,muted,'center'));
    alarmKeys.forEach((kind,i)=>{
      const y=134+i*67, low=kind==='voltage', boost=kind==='boost';
      line(23,y-32,617,y-32);
      label(kind.toUpperCase(),24,y-8,17,paper);
      label(low?'LOW   /   V':'HIGH   /   '+(boost?units.pressure:units.temperature),24,y+14,14,muted);
      c[kind].forEach((value,j)=>{
        const focus=draft&&field===3*i+j;
        if(focus)rect(xs[j]-62,y-26,124,52,amber);
        const text=j===2?fixed(value/1000,1):low?fixed(value/10,1):boost?units.boostText(value/100):units.temp(value,1);
        number(text,xs[j],y,32,110,focus?ink:j===0?amber:paper);
      });
    });
    note('Hold past trigger to alert. LOW trips below its limit. Missing data resets.');
  }
  function display(c){
    label('STREET   /   PREFERENCES',24,77,16,paper);label('PREVIEW',616,77,14,amber,'right');
    const u=streetUnits(c),rows=[
      ['SPEED  +  TRIP',u.speed+'  /  '+u.distance,u.velocity(100)+' '+u.speed],
      ['ENGINE',u.engine,u.rev(c.shift)+' '+u.engine],
      ['BOOST',u.pressure,u.boostText(1)+' '+u.pressure],
      ['TEMPERATURE',u.temperature,u.temp(100)+' '+u.temperature],
      ['ECONOMY',u.economy,u.fuel(10)+' '+u.economy],
      ['SCREEN',c.brightness,c.brightness==='Night'?'DIMMED':'FULL']
    ];
    rows.forEach(([title,unit,value],j)=>{
      const y=122+j*44, focus=draft&&field===j;
      if(focus)rect(17,y-21,606,42,amber);else line(21,y-22,617,y-22,dark);
      label(title,26,y,15,focus?ink:muted);
      label(unit,277,y,19,focus?ink:paper);
      label(value,609,y,18,focus?ink:accent,'right');
    });
    note('Example values. Screen dimming affects the demo, not device brightness.');
  }
  function recording(c){
    const s=streams[STREET], samples=[s.fix,s.lat_g,s.rpm,s.coolant_c], rates=targets(c);
    const presets={1:'ECO',5:'NORMAL',10:'SPORT',25:'CIRCUIT'};
    label('STREET   /   FULL REPLAY',24,73,16,paper);
    label('PREVIEW ONLY   /   NO UPLOAD',615,73,15,accent,'right');
    const xs=[26,176,360,469,610];
    ['CHANNEL','LIMIT  /  Hz','USABLE Hz','KEEP Hz','COUNT'].forEach((title,j)=>label(title,xs[j],113,13,muted,j<2?'left':'right'));
    rateKeys.forEach((key,j)=>{
      const rate=rates[j],y=157+j*54,focus=draft&&field===j;
      const {usable,hz,kept}=coverage(samples[j],rate,j===0);
      if(focus)rect(18,y-25,604,50,amber);else line(22,y-26,618,y-26);
      const keyName=['GPS FIX','IMU  /  LAT','OBD  /  RPM','OBD  /  °C'][j];
      const prefix=c[key]==null?(j===1?'GPS':'MODE'):j===0?presets[rate]:'';
      const display=prefix?`${prefix}   ${rate}`:String(rate);
      [keyName,display,fixed(usable,2),fixed(hz,2),kept].forEach((value,k)=>{
        label(value,xs[k],y,k<2?16:19,focus?ink:k===1?accent:k===3&&rate>hz?amber:paper,k<2?'left':'right');
      });
    });
    label('10 Hz input grid   /   valid samples only   /   coolant shown for temperatures',25,354,14);
    note('GPS preset also drives IMU unless overridden. OFF keeps no samples.');
  }
  function panel(m,p){
    if(failure||pending){
      label(failure?'LOCAL PREFERENCES':'DEVELOPER WORKBENCH',24,111,17,accent);
      label(pending||savedStatus,22,195,46,failure?bad:paper);
      if(failure){
        label(failure,24,266,19,paper,'left',590);
        note('Reload preferences before editing. No new settings applied.',amber);
      }
      return;
    }
    if(discard){
      label('UNSAVED CHANGES',25,99,17,amber);
      label('DISCARD EDITS?',21,194,54,paper);
      line(24,248,616,248,amber,2);label('Applied settings will not change.',25,288,22,muted);return;
    }
    if(locked(m,p)){
      label('PROFILE REQUIRED',23,151,37,amber);label('Choose ZC33S in Vehicle to enable this setting.',24,223,22,paper);
      note('Unknown vehicle   /   no shift or vehicle alerts.');return;
    }
    if(m===DEVICES&&p>=2&&p<=4){instruments(p);return}
    const c=draft??config;
    if(m===DEVICES){
      if(p===5)sources(c);
      else if(p===6)diagnostics();
      else if(p===1)bluetooth();
      else overview();
    }else [vehicle,threshold,alerts,display,recording][p](c);
  }
  return {action,hints,panel,load:()=>exchange(),issue:()=>failure?savedStatus:'',
    status:()=>discard?'CONFIRM':draft?'EDIT  /  UNSAVED':pending||savedStatus||'REPLAY PAUSED'};
})();
