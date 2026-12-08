const driverWorkNav=document.createElement('nav');
driverWorkNav.id='driverWorkNav';
driverWorkNav.setAttribute('aria-label','配送日期');
driverWorkNav.innerHTML=`<button type="button" class="btn alt" aria-pressed="true" data-driver-view="today">今日配送</button>
  <button type="button" class="btn alt" aria-pressed="false" data-driver-view="tomorrow">填寫明日數量</button>`;
document.getElementById('routeSwitcher').before(driverWorkNav);
let tomorrowLoading=false;

driverWorkNav.addEventListener('click',async event=>{
  const button=event.target.closest('button[data-driver-view]');
  if(!button)return;
  const view=button.dataset.driverView;
  document.body.dataset.driverView=view;
  for(const entry of driverWorkNav.querySelectorAll('button')){
    entry.setAttribute('aria-pressed',String(entry===button));
  }
  if(view==='today'||tomorrowLoading)return;
  const panel=document.getElementById('tomorrowPrefill');
  if(panel.querySelector('.driver-tomorrow-stop'))return;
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
