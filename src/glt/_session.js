// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// One disposable, confirmed virtual stint. Playback controls are distinct from
// the lap clock: pausing timing does not stop the slot or its sensor trace.
const stint=(()=>{
  const {length_m,stint:plan}=data.track,approach=plan.approach;
  const pit=10000,gate=pit+approach.length*step,finish=gate+plan.timed_ms;
  const returnPit=gate+data.circuit.speed_kmh.length*step;
  const durations=[30000,60000,90000];
  let durationIndex=1,run=null,review='',blockedUntil=0;
  const limit=()=>durations[durationIndex];
  // Match draw()'s sample, especially between the 72.840 s crossing and its
  // first post-finish observation. Never add a lap to the last pre-gate point.
  const elapsed=()=>run?Math.floor(clocks[CIRCUIT]/step)*step:0;
  const present=()=>run!==null;
  const isSession=()=>mode===CIRCUIT&&selected[CIRCUIT]===8;
  const flying=()=>elapsed()>=gate&&elapsed()<finish;
  const parked=()=>elapsed()<pit||elapsed()>=returnPit;
  const eligible=()=>elapsed()>=finish&&!run.invalid;
  const frozen=()=>!!review||!!run?.ended||(isSession()&&!run);
  const phase=()=>!run?'STAGED':run.ended?'ENDED':parked()?'PIT':elapsed()<gate?'OUT LAP':flying()?'LAP 04':'IN LAP';
  function start(){
    run={timing:true,ended:false,invalid:'',oldClock:clocks[CIRCUIT],oldPause:paused};
    // Prefix with a stationary pit and the observed approach. Append a parked
    // sample, held past the clip until the user explicitly ends the slot.
    const replay={};
    for(const [key,series] of Object.entries(data.circuit)){
      const waiting=Array(pit/step).fill(null);
      replay[key]=waiting.concat(approach.map(f=>f[key]??null),series,null);
    }
    streams[CIRCUIT]=replay;clocks[CIRCUIT]=0;paused=false;
  }
  function leave(){
    streams[CIRCUIT]=data.circuit;clocks[CIRCUIT]=run.oldClock;paused=run.oldPause;
    run=null;blockedUntil=0;
  }
  function advance(ms){
    const before=elapsed();clocks[CIRCUIT]+=ms;
    if(before<gate&&elapsed()>=gate&&!run.timing)run.invalid='INVALID  /  TIMING PAUSED';
    if((before<pit&&elapsed()>=pit)||(before<returnPit&&elapsed()>=returnPit)){
      blockedUntil=0;controls();
    }
  }
  function action(a){
    if(review){
      if(a==='cancel')review='';
      if(a==='accept'){
        if(review==='ARM')start();
        else if(review==='EXCLUDE')run.invalid='EXCLUDED';
        else {run.ended=true;if(elapsed()<finish)run.invalid='NO COMPLETE LAP'}
        review='';
      }
      return true;
    }
    if(run&&['seekForward','seekBack','forward','back'].includes(a)){
      if(!run.ended&&(a==='seekForward'||a==='forward'))advance(5000);
      return true;
    }
    if(!isSession()){
      if(run&&(onCourseSelect()||selected[CIRCUIT]===5||run.ended)&&a==='accept'){selected[CIRCUIT]=8;return true}
      return !!run&&(onCourseSelect()||run.ended)&&['accept','scan','play','cancel'].includes(a);
    }
    blockedUntil=0;
    if(!run){
      if(a==='forward'||a==='back')durationIndex=(durationIndex+(a==='forward'?1:2))%3;
      else if(a==='accept')review='ARM';
      else return false;
    }else if(run.ended){
      if(a==='cancel')leave();
      else if(a!=='play'&&a!=='accept')return false;
    }else if(['accept','cancel','scan'].includes(a)){
      if(!parked())blockedUntil=elapsed()+2000;
      else if(a==='accept')run.timing=!run.timing;
      else if(a==='cancel')review='END';
      else if(eligible())review='EXCLUDE';
    }else return false;
    return true;
  }
  function hints(){
    const accept=s=>['accept','ENTER','A',s],cancel=s=>['cancel','ESC','B',s];
    const page=['next','Z C','L2 R2','PAGE'],list=['list','TAB','SELECT','LIST'];
    if(review)return [accept('CONFIRM'),cancel('CANCEL')];
    if(!isSession()){
      if(onCourseSelect()||selected[CIRCUIT]===5||run.ended)return [page,accept('SESSION'),list];
      return [page,['seekForward',']','R-STICK','+5 s'],['play','SPACE','Y',paused?'PLAY':'PAUSE'],list];
    }
    if(!run)return [page,['forward','↑ ↓','D-PAD','DURATION'],accept('ARM'),list];
    if(run.ended)return [cancel('EXIT DRILL'),list];
    const result=[page,['seekForward',']','R-STICK','+5 s']];
    if(parked()){
      result.push(accept(run.timing?'TIMING OFF':'RESUME'));
      if(eligible())result.push(['scan','X','X','EXCLUDE']);
      result.push(cancel('END'));
    }else result.push(['play','SPACE','Y',paused?'PLAY':'PAUSE'],list);
    return result;
  }
  function distance(f){
    const end=length_m-approach[0].distance_m;
    if(elapsed()<pit)return 0;
    if(elapsed()<gate)return f.distance_m-approach[0].distance_m;
    if(elapsed()>=returnPit)return end+length_m+data.circuit.distance_m.at(-1);
    return f.distance_m==null?null:end+(elapsed()>=finish?length_m:0)+f.distance_m;
  }
  function title(){
    if(!run)return 'PARKED SETUP';
    if(run.ended)return 'DRILL ENDED';
    if(elapsed()>=limit()&&elapsed()<limit()+5000)return 'TIME UP  /  '+phase();
    return phase()+'  /  '+(run.timing?'ARMED':'TIMING OFF');
  }
  function panel(f){
    const t=elapsed(),remaining=Math.max(0,limit()-t),done=eligible();
    if(review){
      label('PARKED   /   VIRTUAL CIRCUIT',23,85,16,accent);
      label(review==='ARM'?'ARM CLOSED RUN?':review==='END'?'END SESSION?':'EXCLUDE LAP 04?',22,175,39,paper);
      line(22,226,618,226);
      label(review==='ARM'?'Confirm closed use of this fictional 1.80 km layout.':review==='END'?
        'Stop the slot. Unfinished laps will not count.':'Remove this result from the slot best.',23,272,20,paper);
      label('Rehearsal only. No stored laps or records will change.',23,316,16);return;
    }
    label('VIRTUAL CIRCUIT   /   '+limit()/1000+' s',22,75,16,accent);
    label(phase(),617,75,18,parked()?good:paper,'right');
    metric(23,117,279,'ELAPSED',clock(t/1000),'',paper,65);
    metric(339,117,278,'REMAINING',clock(Math.ceil(remaining/1000)),'',remaining<=10000?amber:accent,65);
    rect(22,225,595,9,dark);rect(22,225,595*(1-remaining/limit()),9,remaining<=10000?amber:accent);
    const metres=distance(f);
    label(metres==null?'-- km':fixed(metres/1000,3)+' km',22,264,22,paper);
    const text=t<blockedUntil?'PIT ONLY   /   Moving replay':!run?'PIT  ›  OUT  ›  LAP 04  ›  IN  ›  PIT':
      run.invalid||(done?'L04   '+lapTime(plan.timed_ms)+'   /   VALID':run.timing?'TIMING ARMED':'TIMING PAUSED');
    label(text,617,264,17,t<blockedUntil||run?.invalid?amber:done?good:paper,'right',421);
    line(22,289,618,289);
    const best=done?plan.timed_ms:null;
    const faster=previous=>done?Math.min(previous,best):previous;
    for(const [i,name,v] of [[0,'SLOT BEST',best],[1,'DAY BEST',faster(plan.day_ms)],[2,'ALL TIME',faster(plan.historical_ms)]]){
      const x=22+i*205;label(name,x,314,14);number(lapTime(v),x+91,356,34,182,i?paper:accent);
    }
    const note=!run?'Practice slot. Only a complete flying lap can count.':run.ended?'Slot closed. Exit to restore the original lap replay.':
      !remaining?'TIME UP   /   End manually in the pit.':remaining<=10000?'FINAL 10 s   /   Slot stays open at zero.':
      !run.timing?'Slot clock and sensor playback continue.':parked()?'Stationary pit. Timing controls unlocked.':'Controls locked until the next stationary pit.';
    label(note,22,405,15,remaining<=10000?amber:muted,'left',595);
  }
  function intercept(f,page){
    if(isSession()){panel(f);return true}
    if(!run)return false;
    if(page===11){
      label('COURSE LOCKED',23,164,37,amber);
      label('Return to Session and exit the drill to switch profiles.',24,236,18,paper);return true;
    }
    if(!run.ended&&page!==5&&!parked()&&(page>=6||(flying()&&!run.invalid)))return false;
    if(page<=3&&f.finish_ms!=null&&!run.ended){
      label('LAP 04   /   '+(run.invalid?'INVALID':'SLOT BEST'),320,116,20,run.invalid?muted:good,'center');
      number(run.invalid?'--':lapTime(f.finish_ms),320,216,102,556,run.invalid?muted:good);
      label(run.invalid||'IN LAP   /   OUT OF COMPETITION',320,325,18,muted,'center');return true;
    }
    label('SESSION   /   '+phase(),22,82,17,accent);
    label(run.invalid||(eligible()?'LAP 04   /   VALID':flying()?'NO FINISH YET':'NOT A TIMED LAP'),22,161,27,paper);
    number(eligible()?lapTime(plan.timed_ms):'--',320,251,82,488,good);
    label('PIT, OUT and IN are excluded. No stored PB changes.',22,382,16);
    return true;
  }
  return {present,isSession,frozen,action,hints,advance,intercept,title,elapsed};
})();
