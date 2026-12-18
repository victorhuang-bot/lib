const driverWorkNav=document.createElement('nav');
driverWorkNav.id='driverWorkNav';
driverWorkNav.setAttribute('aria-label','配送日期');
driverWorkNav.innerHTML=`<button type="button" class="btn alt" aria-pressed="true" data-driver-view="today">今日配送 <span data-driver-date="today"></span></button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="tomorrow">填寫明日數量 <span data-driver-date="tomorrow"></span></button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="history">歷史紀錄（12 個月）</button>`;
document.getElementById('routeSwitcher').before(driverWorkNav);
let tomorrowLoading=false;
let driverHistoryRequest=0;
let driverHistorySelection={month:'',branch:'',page:1};

async function loadDriverHistory(selection=driverHistorySelection){
  const panel=document.getElementById('driverHistory');
  const changingPage=selection.page!==driverHistorySelection.page;
  const request=++driverHistoryRequest;
  const active=()=>request===driverHistoryRequest&&document.body.dataset.driverView==='history'
    &&document.getElementById('unlock').classList.contains('hidden');
  panel.classList.remove('hidden');
  panel.innerHTML='<p role="status">載入歷史紀錄…</p>';
  const query=new URLSearchParams({page:String(selection.page||1),branch:selection.branch||''});
  if(selection.month)query.set('month',selection.month);
  try{
    const result=await dapi('/api/driver/history?'+query.toString());
    if(!active())return;
    driverHistorySelection={month:result.month,branch:selection.branch||'',page:result.page};
    panel.innerHTML=`<section class="card driver-history-controls">
      <h2>歷史配送紀錄</h2>
      <p>查詢最近 12 個月本人負責的配送（含跨線支援），僅供查看。</p>
      <form id="driverHistoryForm">
        <label for="driverHistoryMonth">配送月份</label>
        <select id="driverHistoryMonth">${result.months.map(m=>`<option value="${escapeText(m)}" ${m===result.month?'selected':''}>${escapeText(m.slice(0,4))} 年 ${Number(m.slice(5))} 月</option>`).join('')}</select>
        <label for="driverHistoryBranch">分館名稱（選填）</label>
        <input type="search" id="driverHistoryBranch" maxlength="100" placeholder="輸入分館名稱" value="${escapeText(selection.branch||'')}">
        <button class="btn big" type="submit">查詢紀錄</button>
      </form>
      <p class="driver-history-result" role="status">共 ${result.total} 筆・第 ${result.page} / ${result.pages} 頁</p>
      </section>
      ${result.rows.length?result.rows.map(driverHistoryCard).join(''):'<div class="card">此月份及分館沒有符合條件的配送紀錄。</div>'}
      <nav class="driver-history-pages" aria-label="歷史紀錄換頁">
        <button class="btn alt" type="button" data-history-page="prev" ${result.page<=1?'disabled':''}>上一頁</button>
        <button class="btn alt" type="button" data-history-page="next" ${result.page>=result.pages?'disabled':''}>下一頁</button>
      </nav>`;
    const form=panel.querySelector('#driverHistoryForm');
    form.addEventListener('submit',event=>{
      event.preventDefault();
      void loadDriverHistory({month:panel.querySelector('#driverHistoryMonth').value,
        branch:panel.querySelector('#driverHistoryBranch').value.trim(),page:1});
    });
    panel.querySelector('[data-history-page="prev"]').addEventListener('click',()=>void loadDriverHistory({...driverHistorySelection,page:result.page-1}));
    panel.querySelector('[data-history-page="next"]').addEventListener('click',()=>void loadDriverHistory({...driverHistorySelection,page:result.page+1}));
    if(changingPage)panel.scrollIntoView({block:'start'});
  }catch(error){
    if(!active())return;
    panel.innerHTML=`<div class="card"><p role="alert">無法載入歷史紀錄：${escapeText(error.message)}</p><button class="btn big" type="button">重新查詢</button></div>`;
    panel.querySelector('button').addEventListener('click',()=>void loadDriverHistory({month:'',branch:'',page:1}));
  }
}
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
  document.body.dataset.driverView=view;
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry===button));
  }
  document.getElementById('driverTitle').textContent=view==='history'?'歷史配送紀錄':view==='tomorrow'?'填寫明日數量':'今日配送';
  if(view==='history'){
    await loadDriverHistory();
    return;
  }
  if(view==='today'||tomorrowLoading)return;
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
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry.dataset.driverView==='today'));
  }
  const panel=document.getElementById('tomorrowPrefill');
  panel.classList.add('hidden');
  panel.replaceChildren();
  driverHistoryRequest++;
  driverHistorySelection={month:'',branch:'',page:1};
  const history=document.getElementById('driverHistory');
  history.classList.add('hidden');
  history.replaceChildren();
}).observe(driverUnlock,{attributes:true,attributeFilter:['class']});
