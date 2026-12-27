// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
// Both selectors operate on separate streams. Never carry a clock or a
// previous frame from one course into another when the user confirms.
function profilePicker(target,names,render,select){
  let active=0, choice=0, confirming=false;
  function action(a){
    if(a==='cancel'){
      if(!confirming)selected[target]=0;
      confirming=false;choice=active;return true;
    }
    if(a==='accept'){
      if(!confirming){confirming=true;return true}
      confirming=false;
      if(choice!==active){
        active=choice;
        streams[target]=select(active);
        frames[target]={};clocks[target]=0;
      }
      selected[target]=0;return true;
    }
    if(confirming)return true;
    if(a==='forward'||a==='back'){
      choice=(choice+(a==='forward'?-1:1)+names.length)%names.length;return true;
    }
    if(['left','right','prev','next','mode','prevMode','list'].includes(a))choice=active;
    return false;
  }
  function hints(){
    const cancel=['cancel','ESC','B','CANCEL'];
    return confirming?[['accept','ENTER','A','CONFIRM'],cancel]:[
      ['next','← →','L2 R2','PAGE'],['back','↑ ↓','D-PAD','CHOOSE'],['accept','ENTER','A','REVIEW'],cancel,['list','TAB','SELECT','LIST']
    ];
  }
  return {action,hints,panel:()=>render(choice,active,confirming),active:()=>active};
}

// The public profile replaces the entire replay and navigator, not just the gauge.
const courses=(()=>{
  const closed=pages[CIRCUIT], road=['GPS Check','Course Select'];
  const {fix,satellites,accuracy_m}=data.street;
  const signalOnly={fix,satellites,accuracy_m};
  const names=['Virtual Circuit','Jingu Gaien'];
  function panel(choice,active,confirming){
    label(confirming?'CONFIRM PROFILE':'REPLAY PROFILE',24,77,16,confirming?amber:accent);
    label('SYNTHETIC ONLY',615,77,15,muted,'right');
    names.forEach((name,i)=>{
      const y=101+97*i,focus=i===choice,color=i?amber:accent;
      if(focus){rect(24,y,592,87,dark);rect(24,y,6,87,color)}
      else line(24,y+87,616,y+87);
      label(pad2(i+1),48,y+29,18,focus?color:muted);
      label(name,96,y+29,26,focus?paper:muted);
      label(i?'PUBLIC ROAD   /   ~1.38 km clockwise':'CLOSED COURSE   /   1.80 km',96,y+61,16,color);
      if(active===i)label('ACTIVE',595,y+30,15,color,'right');
    });
    label(confirming?'Use '+names[choice]+'?':choice?'GPS signal check only':'Closed-course simulation',24,331,23,choice?amber:accent);
    label(choice?'No position, verified gate or competition.':'Fictional layout. Not a real venue or location check.',24,369,17,paper);
    label(choice?'Plays sample satellite and accuracy readings.':'Use the virtual profile only for closed-course replay.',24,399,15);
  }
  function signal(f){
    const ok=f.fix>=2, color=ok?accent:amber;
    label('SYNTHETIC SIGNAL',24,78,16,accent);
    label('GPS CHECK ONLY',614,78,15,amber,'right');
    label(ok?`${f.fix}D FIX`:'NO FIX',22,150,53,color,'left',196);
    metric(244,114,156,'SATELLITES',fixed(f.satellites),'SV',paper,55);
    metric(445,114,166,'ACCURACY',ok?fixed(f.accuracy_m,1):'--','m',paper,55);
    label('SATELLITE COUNT',24,232,14);label('32 SV',615,232,14,muted,'right');
    trace('satellites',24,253,588,76,0,32,color);
    line(24,350,616,350);
    label('Public road   /   ~1.38 km clockwise',24,376,18,paper);
    label('Sample readings only. No on-site position or verified gate.',24,404,15);
  }
  const pick=profilePicker(CIRCUIT,names,panel,active=>{
    pages[CIRCUIT]=active?road:closed;
    return active?signalOnly:data.circuit;
  });
  return {...pick,publicRoad:()=>pick.active()===1,signal};
})();
