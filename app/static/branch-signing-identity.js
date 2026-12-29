// Shared by first signing, historical late signing and corrections.
// Roster names are DOM text only; submitted IDs are validated again by the server.
let branchSigningChoiceEpoch = 0;
function branchSigningIdentityMarkup() {
  return `<section class="signing-identity" aria-label="選擇本站簽收人員">
    <p class="branch-signer-reminder"><strong>請先選擇簽收人員，再手寫簽名。</strong></p>
    <label for="signer">簽收人員</label>
    <select id="signer" required disabled><option value="">請選擇簽收人員</option></select>
    <p id="signerChoiceStatus" role="status" aria-live="polite">載入人員名單…</p>
    <button type="button" class="btn alt" onclick="focusNewBranchSigner()">新增簽收人員</button>
    <button type="button" class="btn alt" onclick="refreshBranchSigningChoices()">重新載入人員</button>
  </section>`;
}
function focusNewBranchSigner() {
  const panel=document.getElementById('branchSigners');
  if(panel?.tagName==='DETAILS')panel.open=true;
  const input = document.getElementById('newBranchSigner');
  if (input) { input.scrollIntoView({block:'center',behavior:'auto'}); input.focus(); }
}
function selectedBranchSigningPerson() {
  const select = document.getElementById('signer');
  if (!select || select.disabled || !select.value) return null;
  const option = select.selectedOptions[0];
  return {signer_id:Number(select.value), signer:option.textContent};
}
// Same minimum footprint as the server, measured in backing-canvas pixels.
function branchSignatureInkState(canvas) {
  if (!canvas) return 'empty';
  const pixels = canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
  let count=0,minX=canvas.width,minY=canvas.height,maxX=-1,maxY=-1;
  for (let i=0;i<pixels.length;i+=4) {
    const darkness=(255-Math.min(pixels[i],pixels[i+1],pixels[i+2]))*pixels[i+3]/255;
    if(darkness<31.5)continue;
    const x=(i/4)%canvas.width,y=Math.floor(i/4/canvas.width);
    count++;minX=Math.min(minX,x);minY=Math.min(minY,y);
    maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);
  }
  if(!count)return 'empty';
  return count>=32&&Math.max(maxX-minX+1,maxY-minY+1)>=24?'valid':'short';
}
function branchSignatureHasInk(canvas) {
  return branchSignatureInkState(canvas)==='valid';
}
// A required correction reason must never be a hidden blocker.
function branchSigningReasonIssue(){
  const correction=document.getElementById('reason');
  const documentReason=document.getElementById('documentReason');
  const required=correction||(!document.getElementById('documentReasonLabel')?.hidden?documentReason:null);
  if(!required||required.value.trim())return null;
  const other=document.getElementById(required.id+'-choice-other');
  return {id:required.id,message:other?.checked?'請填寫「其他」更正原因。':'請先勾選更正原因；原數量無誤可選「數量無誤，重新簽名」。'};
}
function focusBranchSigningReason(){
  const issue=branchSigningReasonIssue();
  if(!issue)return false;
  const picker=document.getElementById(issue.id+'-picker');
  const detail=document.getElementById(issue.id+'-other');
  picker?.scrollIntoView({block:'center'});
  const target=detail&&!detail.hidden?detail:picker?.querySelector('input[type=checkbox]');
  target?.focus({preventScroll:true});
  return true;
}
function updateBranchSigningReady() {
  const person = confirmedBranchQuantities && selectedBranchSigningPerson();
  const canvas = document.querySelector('#sig');
  const reasonIssue=branchSigningReasonIssue();
  const button = document.getElementById('branchSignBtn') || document.getElementById('branchCorrectBtn');
  const ink=branchSignatureInkState(canvas);
  const pending=typeof branchSending!=='undefined'&&branchSending;
  const canDraw=Boolean(person&&!reasonIssue&&!pending);
  if(canvas){
    canvas.style.pointerEvents=canDraw?'auto':'none';
    canvas.style.opacity=canDraw?'1':'0.5';
    canvas.setAttribute('aria-disabled',String(!canDraw));
  }
  if(button)button.disabled=!canDraw||ink!=='valid';
  const notice=document.getElementById('branchSignatureNotice');
  const message=!confirmedBranchQuantities?'請先確認四項數量。':reasonIssue?reasonIssue.message:!person?'請先選擇簽收人員，再手寫簽名。':ink==='short'?'簽名筆跡過少，請清除後重新完成手寫簽名。':ink==='valid'?'簽名筆跡已符合基本檢查，可以送出。':'已選擇簽收人員，請在下方簽名框完成手寫簽名。';
  if(notice&&notice.textContent!==message)notice.textContent=message;
  if(notice)notice.classList.toggle('notice',Boolean(reasonIssue||!person||ink==='short'));
  const submitNotice=document.getElementById('branchSubmitNotice');
  if(submitNotice){
    submitNotice.textContent=pending?'簽名送出中…':button?.disabled?'尚未完成：'+message:'已完成核對與簽名，請按下綠色送出按鈕。';
    submitNotice.classList.toggle('notice',Boolean(button?.disabled&&!pending));
  }
  const jump=document.getElementById('branchReasonJump');
  if(jump)jump.hidden=!reasonIssue;
  if(typeof syncBranchSignDock==='function')syncBranchSignDock();
}
async function refreshBranchSigningChoices() {
  const select=document.getElementById('signer');
  if(!select || select.tagName!=='SELECT')return;
  const epoch=++branchSigningChoiceEpoch;
  const previous=selectedBranchSigningPerson();
  const status=document.getElementById('signerChoiceStatus');
  select.disabled=true; updateBranchSigningReady();
  try {
    const rows=await bapi('/api/branch-session/signers');
    if(epoch!==branchSigningChoiceEpoch || document.getElementById('signer')!==select)return;
    const placeholder=document.createElement('option');placeholder.value='';placeholder.textContent='請選擇簽收人員';
    select.replaceChildren(placeholder);
    for(const row of rows.filter(row=>row.active)) {
      const option=document.createElement('option');option.value=String(row.id);option.textContent=row.name;select.append(option);
    }
    select.value='';
    // Never pick the first person; invalidate stale names after rename/deactivation.
    if(previous && rows.some(row=>row.active&&row.id===previous.signer_id&&row.name===previous.signer))select.value=String(previous.signer_id);
    select.disabled=select.options.length===1;
    status.textContent=select.disabled?'沒有可用人員，請先新增簽收人員，再從名單選擇。':'請自行選擇簽收人員；新增或改名後請再次核對。';
  } catch(error) {
    if(epoch!==branchSigningChoiceEpoch || document.getElementById('signer')!==select)return;
    select.value='';select.disabled=true;status.textContent='人員名單載入失敗：'+error.message+'；請重新載入。';
  }
  updateBranchSigningReady();
}
function initBranchSigningIdentity() {
  const select=document.getElementById('signer'), canvas=document.querySelector('#sig');
  const readSignature=sigPad(canvas);
  getSig=()=>branchSignatureHasInk(canvas)?readSignature():'';
  select.addEventListener('change',()=>{
    // A signature belongs to the selected person; switching people requires fresh ink.
    canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);
    updateBranchSigningReady();
  });
  canvas.addEventListener('pointermove',()=>queueMicrotask(updateBranchSigningReady));
  canvas.addEventListener('pointerup',()=>queueMicrotask(updateBranchSigningReady));
  canvas.addEventListener('pointerdown',event=>{
    try{canvas.setPointerCapture(event.pointerId)}catch{}
  });
  canvas.addEventListener('pointercancel',()=>{canvas.onpointerup?.();queueMicrotask(updateBranchSigningReady)});
  canvas.addEventListener('lostpointercapture',()=>{canvas.onpointerup?.();queueMicrotask(updateBranchSigningReady)});
  document.getElementById('reason')?.addEventListener('input',updateBranchSigningReady);
  document.getElementById('documentReason')?.addEventListener('input',updateBranchSigningReady);
  updateBranchSigningReady();
  return refreshBranchSigningChoices();
}
