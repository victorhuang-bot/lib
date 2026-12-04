let dispatchData;
const dispatchDialog=()=>document.getElementById('dispatchDialog');

async function openEmergencyDispatch(){
  const host=dispatchDialog();
  host.innerHTML=`<h2>緊急調度</h2><label>配送日期<input id="dispatchDay" type="date"></label>
    <label>來源路線<select id="dispatchRoute"></select></label><div id="dispatchFields"></div>
    <p id="dispatchStatus" role="status"></p><button class="btn alt" onclick="dispatchDialog().close()">關閉</button>`;
  host.querySelector('#dispatchDay').onchange=()=>loadDispatchRoutes();
  host.querySelector('#dispatchRoute').onchange=renderDispatchFields;
  host.showModal();
  await loadDispatchRoutes();
}

async function loadDispatchRoutes(){
  const day=document.getElementById('dispatchDay');
  const select=document.getElementById('dispatchRoute');
  const status=document.getElementById('dispatchStatus');
  const previous=select.value;
  document.getElementById('dispatchFields').textContent='載入中…';
  try {
    const data=await api('/api/emergency-dispatch'+(day.value?'?service_date='+encodeURIComponent(day.value):''));
    if(!day.value)day.value=data.service_date;
    dispatchData=data;
    select.innerHTML=data.routes.map(r=>`<option value="${r.id}">${routeText(r.code)} 線｜${routeText(r.original_driver||'未指派')}</option>`).join('');
    if(data.routes.some(r=>String(r.id)===previous))select.value=previous;
    status.textContent='';
    renderDispatchFields();
  } catch(error) {
    document.getElementById('dispatchFields').textContent='';
    status.textContent=error.message;
  }
}

function renderDispatchFields(){
  const route=dispatchData.routes.find(r=>r.id===Number(document.getElementById('dispatchRoute').value));
  const fields=document.getElementById('dispatchFields');
  if(!route){fields.textContent='當日尚無配送路線。';return}
  fields.innerHTML=`${routeIdentity(route.code)}
    <form id="dispatchForm"><label>調度範圍<select name="mode">
      <option value="selected">指定分館／改派</option><option value="remaining">整線未完成且可交接站點</option>
      <option value="revoke">撤回支援交還原司機</option></select></label>
    <label id="dispatchDriverLabel">接手司機<select name="driver" required>
       <option value="">選擇司機</option>${dispatchData.drivers.map(d=>`<option value="${d.id}">${routeText(d.name)}</option>`).join('')}</select></label>
    <fieldset><legend>配送站點</legend>${route.stops.map(stop=>`<label class="dispatch-stop">
      <input type="checkbox" name="stop" value="${stop.id}" ${stop.eligible?'':'disabled'}>
      <span>${routeText(stop.branch_name)}｜${routeText(statusText(stop.status))}｜${stop.support_driver_id?'支援':'原線'}：${routeText(stop.owner_name||'未指派')}</span></label>`).join('')||'無站點'}</fieldset>
    <label>原因<select name="reason">${dispatchData.reasons.map(reason=>`<option>${routeText(reason)}</option>`).join('')}</select></label>
    <label>交接備註<textarea name="note" maxlength="500"></textarea></label>
    <label class="dispatch-stop"><input type="checkbox" name="started">已與原責任人確認配送中站點及實物交接</label>
    <button class="btn" type="submit">送出調度</button></form>
    <details><summary>交接紀錄（${route.history.length}）</summary>
      ${route.history.map(h=>`<p>${routeText(h.branch_name)}｜${routeText(h.from_driver)} → ${routeText(h.to_driver)}
        <br>${routeText(h.reason)} ${routeText(h.note)}｜${routeText(h.operator||'司機自主接手')}｜${routeText(h.created_at)}</p>`).join('')}</details>`;
  const form=fields.querySelector('form');
  form.elements.mode.onchange=()=>{
    const mode=form.elements.mode.value;
    form.elements.driver.disabled=mode==='revoke';
    document.getElementById('dispatchDriverLabel').hidden=mode==='revoke';
    for(const box of form.querySelectorAll('[name=stop]')){
      const stop=route.stops.find(s=>s.id===Number(box.value));
      box.checked=false;
      box.disabled=!stop.eligible||mode==='remaining'||(mode==='revoke'&&!stop.support_driver_id);
    }
  };
  form.onsubmit=event=>submitDispatch(event,route);
}

async function submitDispatch(event,route){
  event.preventDefault();
  const form=event.currentTarget;
  const data=new FormData(form);
  const mode=data.get('mode');
  const chosen=data.getAll('stop');
  const selected=route.stops.filter(s=>s.eligible&&(mode==='remaining'||chosen.includes(String(s.id))));
  const status=document.getElementById('dispatchStatus');
  if(!selected.length){status.textContent='請選擇可交接的站點。';return}
  const button=form.querySelector('[type=submit]');
  button.disabled=true;
  try {
    const result=await api('/api/emergency-dispatch/'+route.id,{method:'POST',body:JSON.stringify({
      mode,driver_id:Number(data.get('driver')),reason:data.get('reason'),note:data.get('note'),
      confirm_started:data.has('started'),versions:Object.fromEntries(selected.map(s=>[s.id,s.row_version]))
    })});
    await loadDispatchRoutes();
    status.textContent='已調度 '+result.reassigned+' 站。';
    await loadDash();
    await loadDeliveries();
  } catch(error) {
    status.textContent=error.message;
  } finally {
    button.disabled=false;
  }
}
