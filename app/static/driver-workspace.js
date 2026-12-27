const driverWorkNav=document.createElement('nav');
driverWorkNav.id='driverWorkNav';
driverWorkNav.setAttribute('aria-label','配送日期');
driverWorkNav.innerHTML=`<button type="button" class="btn alt" aria-pressed="true" data-driver-view="today">今日配送 <span data-driver-date="today"></span></button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="tomorrow">填寫明日數量 <span data-driver-date="tomorrow"></span></button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="history">歷史配送紀錄</button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="history-sign">歷史待補簽</button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="history-work">歷史待處理 <span id="historyWorkCount"></span></button>`;
document.getElementById('routeSwitcher').before(driverWorkNav);
let tomorrowLoading=false;
function refreshDriverNavDates(){
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  const parts=Object.fromEntries(today.map(p=>[p.type,p.value]));
  const date=parts.year+'-'+parts.month+'-'+parts.day;
  const next=new Date(Date.parse(date+'T00:00:00Z')+86400000).toISOString().slice(0,10);
  driverWorkNav.querySelector('[data-driver-date="today"]').textContent=driverDateLabel(date);
  driverWorkNav.querySelector('[data-driver-date="tomorrow"]').textContent=driverDateLabel(next);
}
refreshDriverNavDates();
driverWorkNav.addEventListener('focusin',refreshDriverNavDates);

driverWorkNav.addEventListener('click',async event=>{
  const button=event.target.closest('button[data-driver-view]');
  if(!button)return;
  const view=button.dataset.driverView;
  // A second click or leaving this view must not silently discard unsubmitted rows.
  if(document.body.dataset.driverView==='tomorrow'&&hasUnsavedTomorrowQty()&&
      !confirm('明日清單有尚未儲存的箱數。確定離開或重新載入？'))return;
  if(document.body.dataset.driverView==='history-sign'&&historySignDirty()&&
      !confirm('尚有未送出的歷史簽名，確定離開或重新載入？'))return;
  const oldView=document.body.dataset.driverView||'today';
  if(['today','history-work'].includes(oldView)&&view!==oldView&&
      (routeSigns.querySelector('canvas[data-dirty="1"]')||todayDeliveries.some(row=>['o','i'].some(prefix=>{
        const field=document.getElementById(prefix+row.id);
        return field&&field.value!==String((prefix==='o'?row.outbound_final:row.inbound_final)??'');
      })))&&!confirm('配送頁有尚未儲存的箱數或簽名，確定離開？'))return;
  document.body.dataset.driverView=view;
  document.getElementById('driverTitle').textContent=({'today':'今日配送','tomorrow':'填寫明日數量','history':'歷史配送紀錄','history-sign':'歷史待補簽','history-work':'歷史待處理'})[view];
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry===button));
  }
  if(view==='history'){
    await loadDriverHistory();
    return;
  }
  if(view==='history-sign'){await loadHistorySigns();return;}
  if(view==='today'||view==='history-work'){
    if(oldView!==view){selectedRoute=null;taskFilter='all';routeSigns.replaceChildren();await load()}
    return;
  }
  if(tomorrowLoading)return;
  const panel=document.getElementById('tomorrowPrefill');
  // Always refresh target date when opening prefill.
  tomorrowLoading=true;
  panel.classList.remove('hidden');
  panel.textContent='載入明日配送…';
  try{await loadTomorrowPrefill()}
  finally{
    tomorrowLoading=false;
    // An expired login may have hidden the workspace while the request was running.
    if(!document.getElementById('unlock').classList.contains('hidden')){
      panel.classList.add('hidden');
      panel.replaceChildren();
    }
  }
});

const driverUnlock=document.getElementById('unlock');
new MutationObserver(()=>{
  if(driverUnlock.classList.contains('hidden'))return;
  document.body.dataset.driverView='today';
  historyRequest++;
  historySignRequest++;
  document.getElementById('historyWorkCount').textContent='';
  const signs=document.getElementById("driverHistorySigns");
  signs.classList.add("hidden");signs.replaceChildren();
  historyMonth=null;
  const history=document.getElementById('driverHistory');
  history.classList.add('hidden');
  history.replaceChildren();
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry.dataset.driverView==='today'));
  }
  const panel=document.getElementById('tomorrowPrefill');
  panel.classList.add('hidden');
  panel.replaceChildren();
}).observe(driverUnlock,{attributes:true,attributeFilter:['class']});


let historyRequest=0,historyMonth=null;
async function loadDriverHistory(month=historyMonth){
  const panel=document.getElementById('driverHistory');
  const request=++historyRequest;
  const stillCurrent=()=>request===historyRequest&&driverUnlock.classList.contains('hidden')
      &&document.body.dataset.driverView==='history';
  panel.classList.remove('hidden');
  panel.innerHTML='<p role="status">載入歷史配送紀錄…</p>';
  try{
    const data=await dapi('/api/driver/history'+(month?'?month='+encodeURIComponent(month):''));
    if(!stillCurrent())return;
    historyMonth=data.month;
    panel.innerHTML=`<div class="card"><h2>歷史配送紀錄</h2>
      <label for="driverHistoryMonth">選擇月份（最近 12 個月）</label>
      <select id="driverHistoryMonth">${data.months.map(m=>`<option value="${escapeText(m)}" ${m===data.month?'selected':''}>${escapeText(m.slice(0,4))} 年 ${Number(m.slice(5))} 月</option>`).join('')}</select>
      <button type="button" class="btn alt big history-refresh">更新紀錄</button>
      <p role="status">共 ${data.total} 筆本人配送紀錄（含跨線支援）。</p>
      <p>此處僅供查詢；補簽請至「歷史待補簽」，歷史更正請至「歷史待處理」，今日更正仍在「今日配送」。</p></div>
      ${data.records.length?data.records.map(d=>`<details class="card driver-completed-stop driver-history-stop">
        ${driverStopSummary(d)}
        ${d.is_support?'<p>跨線支援</p>':''}
        ${d.document_correction?`<div class="notice driver-correction-notice">更正待確認<br>更正人：${escapeText(d.document_correction.signer)}<br>原因：${escapeText(d.document_correction.reason)}</div>`:''}
        ${driverCountRows(d,null,d.document_correction)}
        <p>簽收人：${escapeText(d.correction_signer_name||d.signer_name||'—')}</p>
        <p>分館簽收時間：${escapeText(fmtDateTime(d.branch_signed_at))}</p>
        <p>司機確認時間：${escapeText(fmtDateTime(d.driver_confirmed_at))}</p>
        ${d.note_final?`<p>備註：${escapeText(d.note_final)}</p>`:''}
      </details>`).join(''):'<p>本月沒有配送紀錄。</p>'}`;
    panel.querySelector('select').addEventListener('change',event=>loadDriverHistory(event.target.value));
    panel.querySelector('.history-refresh').addEventListener('click',()=>loadDriverHistory());
  }catch(e){
    if(!stillCurrent())return;
    panel.innerHTML='<div class="notice" role="status">無法載入歷史紀錄：'+escapeText(e.message)+'</div><button class="btn big" type="button">重新載入</button>';
    panel.querySelector('button').addEventListener('click',()=>{historyMonth=null;loadDriverHistory()});
  }
}

let historySignRequest=0;
function historySignDirty(){
  return !!document.querySelector('#driverHistorySigns canvas[data-dirty="1"]');
}
async function loadHistorySigns(){
  const panel=document.getElementById('driverHistorySigns');
  const request=++historySignRequest;
  const current=()=>request===historySignRequest&&driverUnlock.classList.contains('hidden')&&document.body.dataset.driverView==='history-sign';
  panel.classList.remove('hidden');
  panel.innerHTML='<p role="status">載入歷史待補簽…</p>';
  try{
    const data=await dapi('/api/driver/routes/history-pending');
    if(!current())return;
    panel.innerHTML=`<div class="card"><h2>歷史待補簽</h2><p>最近 12 個月本人尚未簽名的配送路線。</p>
      <button type="button" class="btn alt big history-sign-refresh">更新紀錄</button></div>
      ${data.routes.length?data.routes.map(r=>`<div class="card history-sign-route">
        <div class="driver-stop-heading">${routeIdentity(r.code)}</div>
        <div class="driver-stop-date">${escapeText(r.service_date)}</div>
        <div class="driver-stop-status" data-status="${r.blocked_reason?'pending':'done'}">${escapeText(r.blocked_reason||'待司機補簽')}</div>
        <p>完成運送 ${r.completed}/${r.total} 站</p>
        <button type="button" class="btn big" data-history-route="${r.id}">核對箱數${r.blocked_reason?'':'並補簽'}</button>
      </div>`).join(''):'<p role="status">沒有歷史待補簽路線。</p>'}
      <div id="historySignDetail"></div>`;
    const refresh=()=>{if(!historySignDirty()||confirm('尚有未送出的簽名，確定重新載入？'))loadHistorySigns()};
    panel.querySelector('.history-sign-refresh').onclick=refresh;
    panel.querySelectorAll('[data-history-route]').forEach(button=>button.onclick=async()=>{
      if(historySignDirty()&&!confirm('尚有未送出的簽名，確定改看其他路線？'))return;
      const r=data.routes.find(row=>String(row.id)===button.dataset.historyRoute);
      const detail=document.getElementById('historySignDetail');
      const selection=++historySignRequest;
      const selected=()=>selection===historySignRequest&&detail.isConnected&&driverUnlock.classList.contains('hidden')&&document.body.dataset.driverView==='history-sign';
      detail.innerHTML='<p role="status">載入路線箱數…</p>';
      try{
        const sm=await dapi('/api/driver/routes/'+r.id+'/summary');
        if(!selected())return;
        detail.innerHTML=routeSummaryCard(sm,false,!r.blocked_reason,r,'hrs');
        if(!r.blocked_reason)setupRouteCanvas(r.id,'hrs');
        detail.scrollIntoView({block:'start'});
      }catch(e){if(selected())detail.textContent='無法載入路線：'+e.message}
    });
  }catch(e){
    if(!current())return;
    panel.innerHTML='<p role="status">無法載入歷史待補簽：'+escapeText(e.message)+'</p><button class="btn big" type="button">重新載入</button>';
    panel.querySelector('button').onclick=()=>loadHistorySigns();
  }
}

function refreshHistoryWorkCount(){
  const count=todayDeliveries.filter(row=>row.historical&&row.status!=='STOP_COMPLETED').length;
  const routeCount=todayRoutes.filter(row=>row.historical&&!row.segment_signed_at).length;
  document.getElementById('historyWorkCount').textContent=count||routeCount?'（有待辦）':'';
}
