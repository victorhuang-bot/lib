async function openOfficeDriverInfo() {
  const dialog=document.getElementById('officeDriverInfoDialog');
  dialog.innerHTML=`<h2>代填司機配送資訊</h2>
    <label>配送日期<input type="date" id="officeDriverDay"></label>
    <label>路線<select id="officeDriverRoute"></select></label>
    <label>分館<select id="officeDriverStop"></select></label>
    <div id="officeDriverFields"></div><p id="officeDriverStatus" role="status"></p>
    <button class="btn alt" type="button" onclick="this.closest('dialog').close()">關閉</button>`;
  const day=dialog.querySelector('#officeDriverDay');
  const route=dialog.querySelector('#officeDriverRoute');
  const stop=dialog.querySelector('#officeDriverStop');
  const fields=dialog.querySelector('#officeDriverFields');
  const message=dialog.querySelector('#officeDriverStatus');
  let data,revision=0;

  function renderStop(){
    const row=data?.stops.find(item=>String(item.id)===stop.value);
    fields.replaceChildren();
    if(!row){fields.textContent='此日期與路線沒有配送紀錄。';return}
    const labels={document:'公文－總館送出',document_return:'公文－分館送出',
      outbound:'圖書－倉庫送出',inbound:'圖書－分館送出'};
    const editable=row.eligible;
    fields.innerHTML=`<p>${routeIdentity(row.route_code)} ${routeText(statusText(row.status))}｜責任司機：${routeText(row.owner_name||'未指派')}</p>
      <form><fieldset ${editable?'':'disabled'}><legend>配送數量</legend>
      <div class="formgrid">${Object.entries(labels).map(([key,label])=>`
        <label>${label}（目前：${row.quantities[key]??'未填'}）
        <input type="number" min="0" max="2147483647" step="1" inputmode="numeric"
          name="${key}" value="${row.draft?.quantities[key]??''}"></label>`).join('')}</div>
      </fieldset>
      <p class="muted">數量留白沿用現值，沒有請填 0。</p>
      <label>備註<textarea name="note" maxlength="1000" ${editable?'':'disabled'}>${routeText(row.draft?.note??row.note??'')}</textarea></label>
      ${editable?`<label>代填原因<textarea name="reason" maxlength="500" required>${routeText(row.draft?.reason??'')}</textarea></label>
      <div class="toolbar"><button class="btn alt" type="submit" value="draft">暫存代填</button>
      <button class="btn" type="submit" value="submit">${data.service_date===data.today?'送出並開放簽收':'送出並開放歷史補簽'}</button></div>`:
      '<p>本站目前不可代填。已簽收的數量請由分館走更正流程。</p>'}</form>`;
    fields.querySelector('form').onsubmit=async event=>{
      event.preventDefault();
      const form=event.currentTarget,mode=event.submitter.value;
      const payload={mode,service_date:data.service_date,row_version:row.row_version,
        reason:form.elements.reason.value,note:form.elements.note.value};
      for(const key of Object.keys(labels)){
        const input=form.elements[key];
        if(input.value!=='')payload[key]=input.valueAsNumber;
      }
      if(mode==='submit'){
        const quantities=Object.entries(labels).map(([key,label])=>label+'：'+(payload[key]??row.quantities[key]??'未填'));
        if(!confirm([data.service_date+'｜'+row.branch_name,...quantities,'確認送出配送資訊？'].join('\n')))return;
      }
      day.disabled=route.disabled=stop.disabled=true;
      for(const button of form.querySelectorAll('button'))button.disabled=true;
      try{
        await api('/api/office-driver-info/'+row.id,{method:'POST',body:JSON.stringify(payload)});
        await loadRows();
        message.textContent=mode==='draft'?'已暫存，簽收狀態未變更。':'已開放分館簽收，後續由責任司機確認。';
      }catch(error){
        message.textContent=error.message;
      }finally{
        day.disabled=route.disabled=stop.disabled=false;
        for(const button of form.querySelectorAll('button'))button.disabled=false;
      }
    };
  }

  function renderStops(previous=stop.value){
    const stops=data?.stops.filter(row=>String(row.route_code)===route.value)??[];
    stop.innerHTML=stops.map(row=>`<option value="${row.id}">${routeText(row.branch_code)}｜${routeText(row.branch_name)}</option>`).join('');
    if(stops.some(row=>String(row.id)===previous))stop.value=previous;
    renderStop();
  }

  async function loadRows(){
    const current=++revision,previousRoute=route.value,previousStop=stop.value;
    fields.textContent='載入中…';
    route.disabled=stop.disabled=true;
    message.textContent='';
    try{
      const response=await api('/api/office-driver-info'+(day.value?'?service_date='+encodeURIComponent(day.value):''));
      if(current!==revision||!dialog.open)return;
      data=response;
      day.value=data.service_date;
      day.max=data.today;
      const codes=[...new Set(data.stops.map(row=>String(row.route_code)))];
      route.innerHTML=codes.map(code=>`<option value="${routeText(code)}">${routeText(code)} 線</option>`).join('');
      if(codes.includes(previousRoute))route.value=previousRoute;
      renderStops(previousStop);
    }catch(error){
      if(current!==revision)return;
      data=null;
      route.replaceChildren();
      stop.replaceChildren();
      fields.replaceChildren();
      message.textContent=error.message;
    }finally{
      if(current===revision)route.disabled=stop.disabled=false;
    }
  }
  day.onchange=loadRows;
  route.onchange=()=>renderStops();
  stop.onchange=renderStop;
  dialog.showModal();
  await loadRows();
}
