const driverWorkNav=document.createElement('nav');
driverWorkNav.id='driverWorkNav';
driverWorkNav.setAttribute('aria-label','配送日期');
driverWorkNav.innerHTML=`<button type="button" class="btn alt" aria-pressed="true" data-driver-view="today">今日配送 <span data-driver-date="today"></span></button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="tomorrow">填寫明日數量 <span data-driver-date="tomorrow"></span></button>`;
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
  document.body.dataset.driverView=view;
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry===button));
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
}).observe(driverUnlock,{attributes:true,attributeFilter:['class']});
