// Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
(()=>{
  const key=location.hash.slice(1);
  history.replaceState(null,'',location.pathname);
  // Pasting the launcher address back into this same tab can be fragment-only.
  addEventListener('hashchange',()=>{if(location.hash)location.reload()});
  pages[HISTORY].push('Library');
  const demo=data.archive, size=5;
  let rows=[],issues={},focus=0,menu=null,review=false,opened=null;
  let starting=true,stale=true,busy='',error='',notice='';
  let locked=data.runtime?'CHECKING CORE':'',lease,poll,checking=false,generation=0;
  const intro=()=>!key?'REOPEN LAUNCHER':locked||(starting?'LOADING SETUP':'');
  function welcome(){
    rect(0,0,640,480,ink);
    label('KISEKI APP   /   LOCAL WORKBENCH',24,76,18,accent);
    line(24,105,616,105);
    label(intro(),22,201,42,key?paper:amber);
    if(!key||locked==='ACCESS EXPIRED'){
      label('Open the full address printed by the running launcher.',24,278,19,paper);
      label('Refreshing clears access. After restart use the new address.',24,319,16);
    }else if(locked){
      label('Editor locked. Waiting for a confirmed parked state.',24,278,19,paper);
      label('The display resumes automatically when permitted.',24,319,16);
    }
  }
  function lock(reason){
    clearTimeout(lease);
    generation++;
    const title=({parked_only:'PARKED ONLY',privacy:'PRIVACY',waiting:'STANDBY',
      forbidden:'ACCESS EXPIRED',stale:'NO SIGNAL',hidden:'PAUSED'})[reason]||'CORE OFFLINE';
    if(locked===title)return;
    locked=title;canvas.style.pointerEvents='none';controls();draw();
  }
  async function checkAccess(){
    if(checking||document.hidden||locked==='ACCESS EXPIRED')return;
    clearTimeout(poll);
    checking=true;
    const current=generation;
    try{
      const permit=await request({action:'access'});
      if(permit.parked!==true)return lock('parked_only');
      if(current!==generation||document.hidden)return;
      clearTimeout(lease);
      lease=setTimeout(()=>lock('offline'),1000);
      if(starting)await garage.load();
      // Hide, disconnect and other rejected requests invalidate older checks.
      if(current!==generation||document.hidden)return;
      if(locked){
        locked='';starting=false;canvas.style.pointerEvents='';controls();draw();
      }
    }catch(e){if(current===generation)lock(e.message)}
    finally{
      checking=false;
      if(!document.hidden&&locked!=='ACCESS EXPIRED')poll=setTimeout(checkAccess,250);
    }
  }
  async function start(){
    if(!key)return;
    if(data.runtime){
      document.addEventListener('visibilitychange',()=>document.hidden?lock('hidden'):checkAccess());
      addEventListener('pagehide',()=>lock('hidden'));
      addEventListener('pageshow',e=>{if(e.persisted)checkAccess()});
      addEventListener('offline',()=>lock('offline'));
      return checkAccess();
    }
    await garage.load();
    starting=false;controls();draw();
  }
  const shorten=(id,n)=>id.length<=n?id:id.slice(0,n-9)+'…'+id.slice(-8);
  const source=()=>opened?'LOG '+pad2(opened.index+1)+' / '+shorten(opened.id,12):'SAMPLE PAIR';
  const stateColor=s=>s==='protected'?good:s==='trash'?amber:accent;
  const actions=row=>row.state==='trash'?['restore']:[...(row.best?['open']:[]),
    ...(row.state==='protected'?['unprotect']:['protect','trash'])];
  const descriptions={open:'Read the saved pair in Sessions. No file changes.',
    protect:'Move to Protected. Trash is disabled while protected.',
    unprotect:'Move back to Active. Trash will become available.',
    trash:'Move to Trash. The session can be restored later.',
    restore:'Move back to Active. Reopen to inspect this session.'};
  function message(e){
    switch(e.message){
      case 'forbidden':return 'Access expired. Reopen the complete launcher address.';
      case 'parked_only':return 'Park before refreshing the editor.';
      case 'privacy':return 'Privacy active. Refresh after parking and resuming.';
      case 'conflict':return 'Selection changed. Reload the latest state before retrying.';
      case 'busy':return 'Files are in use. Close other readers or writers first.';
      case 'invalid':return 'Invalid data. Check the local files before retrying.';
      default:return 'Unavailable. Check the launcher and local files.';
    }
  }
  async function request(body){
    if(!key)throw new Error('forbidden');
    const response=await fetch('/api',{method:'POST',credentials:'omit',redirect:'error',
      headers:{'Content-Type':'application/json','X-GLT-Key':key},body:JSON.stringify(body),
      signal:AbortSignal.timeout(body.action==='access'?850:15000)});
    const result=await response.json();
    if(!response.ok){
      if(data.runtime&&body.action!=='access'&&[403,423,503].includes(response.status))lock(result.error);
      throw new Error(result.error);
    }
    if(body.action==='save')stale=true;
    return result;
  }
  function setArchive(archive,selection){
    archiveView=createArchive(archive);
    data.archive=archive;opened=selection;
  }
  async function run(action){
    const row=rows[focus];
    let moved='';
    busy=action==='list'?'READING LIBRARY':action==='open'?'OPENING PAIR':'UPDATING LIBRARY';
    menu=null;review=false;error=notice='';stale=false;
    try{
      if(action!=='list'){
        const result=await request({action,id:row.id,token:row.token});
        if(action==='open'){
          setArchive(result.archive,{id:row.id,index:focus,token:row.token});
          selected[HISTORY]=0;return;
        }
        if(opened)setArchive(demo,null);
        moved='MOVED TO '+result.state.toUpperCase();
        notice=moved+'   /   SAMPLE PAIR IN VIEW';
      }
      const list=await request({action:'list'});
      rows=list.sessions;issues=list.issues;
      focus=Math.max(0,rows.findIndex(item=>item.id===row?.id));
      if(opened&&rows[opened.index]?.token!==opened.token){
        setArchive(demo,null);notice='LIBRARY CHANGED   /   SAMPLE PAIR IN VIEW';
      }
    }catch(e){
      if(opened)setArchive(demo,null);
      rows=[];issues={};focus=0;notice=moved;error=message(e);
    }finally{busy='';controls();draw()}
  }
  function action(a){
    if(busy)return true;
    const move=a==='forward'?-1:a==='back'?1:0;
    if(move||['left','right','seekBack','seekForward'].includes(a))notice='';
    if(menu!==null){
      const options=actions(rows[focus]);
      if(a==='cancel'){
        if(review)review=false;else menu=null;
      }else if(a==='accept'){
        const name=options[menu];
        if(name==='open'||review)run(name);else review=true;
      }else if(!review&&move)menu=(menu+move+options.length)%options.length;
      return true;
    }
    if(a==='scan')run('list');
    else if(a==='cancel')selected[HISTORY]=0;
    else if(a==='accept'&&rows.length){menu=0;notice=''}
    else if(move&&rows.length)focus=(focus+move+rows.length)%rows.length;
    else if(['left','right','seekBack','seekForward'].includes(a)){
      const direction=a==='left'||a==='seekBack'?-1:1;
      focus=clamp(focus+direction*size,0,Math.max(0,rows.length-1));
    }else return false;
    return true;
  }
  function hints(){
    if(busy)return [];
    const cancel=['cancel','ESC','B','CANCEL'],choose=['back','↑ ↓','D-PAD','SELECT'];
    if(review)return [['accept','ENTER','A','CONFIRM'],cancel];
    if(menu!==null)return [choose,['accept','ENTER','A',actions(rows[focus])[menu]==='open'?'OPEN':'REVIEW'],cancel];
    const buttons=[['scan','X','X','REFRESH'],['cancel','ESC','B','SESSIONS']];
    if(rows.length)buttons.unshift(['accept','ENTER','A','ACTIONS']);
    if(rows.length>size)buttons.unshift(['right','← →','R-STICK','PAGE']);
    if(rows.length>1)buttons.unshift(choose);
    return buttons;
  }
  function actionPanel(row){
    const options=actions(row),name=options[menu];
    label(review?'REVIEW FILE MOVE':'SESSION ACTIONS',22,76,16,review?amber:accent);
    label(row.state.toUpperCase(),616,76,15,stateColor(row.state),'right');
    label(row.id,22,118,19,paper,'left',595);
    line(22,145,618,145);
    if(review){
      label(name.toUpperCase()+'?',22,213,42,name==='trash'?bad:amber);
      label('This changes the local library on disk.',23,271,19,paper);
      label('History will return to the sample pair.',23,309,16);
    }else options.forEach((item,i)=>{
      const y=186+i*56,on=menu===i,color=item==='trash'?amber:accent;
      if(on){rect(20,y-23,600,46,dark);rect(20,y-23,5,46,color)}
      label(item.toUpperCase(),42,y,20,on?color:muted);
      label(item==='open'?'READ ONLY':'REVIEW REQUIRED',598,y,14,on?paper:muted,'right');
    });
    line(22,357,618,357);label(descriptions[name],22,392,17,paper,'left',594);
  }
  function panel(){
    if(menu!==null){actionPanel(rows[focus]);return}
    const page=Math.floor(focus/size),start=page*size;
    const skipped=Object.values(issues).reduce((n,c)=>n+c,0);
    label('LOCAL  /  SYNTHETIC',22,72,16,accent);
    if(skipped)label(skipped+' SKIPPED',347,72,14,amber,'right');
    if(rows.length&&!busy)label(`${rows.length} SESSION${rows.length===1?'':'S'}    /    ${page+1} OF ${Math.ceil(rows.length/size)}`,617,72,15,paper,'right');
    if(error&&notice){
      label(notice,22,182,34,good);
      label('Move complete. Library refresh failed.',23,239,19,amber);
      label(error,23,277,17,muted,'left',590);
      return;
    }
    if(busy||error||!rows.length){
      label(busy||(error?'REFRESH REQUIRED':'NO SESSIONS'),22,195,34,error?amber:paper);
      if(!busy)label(error||(skipped?'No readable sessions. Check conflicts or incomplete files.':'Add a closed demo session, then refresh.'),23,252,17,muted,'left',590);
      return;
    }
    label('SESSION',25,111,13);label('STATE',318,111,13);
    label('SAMPLES',521,111,13,muted,'right');label('MISSING',614,111,13,muted,'right');
    for(let i=start;i<Math.min(start+size,rows.length);i++){
      const row=rows[i],y=146+(i-start)*40,on=i===focus;
      if(on){rect(17,y-18,606,36,dark);rect(17,y-18,4,36,accent)}
      label(pad2(i+1),26,y,14,opened?.id===row.id?good:muted);
      label(shorten(row.id,23),63,y,16,on?paper:muted,'left',238);
      label(row.state.toUpperCase(),318,y,15,stateColor(row.state));
      label(row.counts.samples,521,y,16,paper,'right',82);
      label(row.counts.missing,614,y,16,row.counts.missing?amber:muted,'right',78);
    }
    const r=rows[focus];
    line(20,334,620,334);label(r.id,22,353,15,paper,'left',594);
    label(`${r.recording_state.toUpperCase()}   /   ${r.counts.laps} LAPS   /   ${r.size_bytes} B`,22,380,14,muted,'left',370);
    label(r.best?'PAIR  '+lapTime(Math.round(r.best.duration_ns/1e6)):r.state==='trash'?'RESTORE FIRST':'METADATA ONLY',615,380,15,r.best?good:muted,'right');
    label(notice||(skipped?'Skipped: '+Object.entries(issues).map(([k,n])=>`${k} ${n}`).join('   /   '):'File moves require review. No permanent deletion.'),22,407,14,notice?good:skipped?amber:muted,'left',590);
  }
  return {action,panel,hints,source,request,message,start,intro,welcome,
    enter:()=>{if(stale&&!busy)run('list')},opened:()=>opened?.id};
})()