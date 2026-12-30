function branchQuantityMarkup(correction=false, late=false) {
  const fields=branchQuantityFields.map(([key,id])=>[key,correction?'corrected-'+key:id]);
  const draft=correction?data.office_quantity_draft?.quantities:null;
  return `${quantityGroupsMarkup(key=>{
    const id=fields.find(([field])=>field===key)[1];
    const current=data[key+'_final'];
    const source=draft?.[key]!=null?'總館建議更正':data.quantity_sources?.[key]??(current!=null?'既有配送紀錄':'');
    return quantityFieldMarkup(key,id,correction?(draft?.[key]??current):current,current,source,!correction&&!late&&key==='outbound'&&current!=null,deliveryQuantityFields[key].kind!=='book-box');
  },()=>'',true)}
  <p class="muted">四項數量皆須填妥才能簽名；已填的數量可沿用，沒有收送請填 0。</p>
  <p id="quantityMissingNotice" class="notice" role="status" hidden>尚有數量未填，沒有收送請填 0，填妥後才能簽名。</p>
  <section id="quantityReview" class="quantity-review" hidden>
    <table>
      <caption>已確認的四項數量</caption>
      <thead><tr>${deliveryQuantityGroups.map(group=>
        `<th scope="col" class="quantity-review-direction quantity-${group.id}">${group.arrow} ${group.title}</th>`
      ).join('')}</tr></thead>
      <tbody>${[0,1].map(index=>`<tr>${deliveryQuantityGroups.map(group=>{
        const key=group.fields[index];
        return `<td>${quantityReadoutMarkup(key,`<strong data-review="${key}"></strong>`)}</td>`;
      }).join('')}</tr>`).join('')}</tbody>
    </table>
    <p id="quantityReviewWarnings" class="quantity-warning" role="status"></p>

  </section>`;
}

function activeBranchQuantityFields(){
  const correction=Boolean(document.getElementById('corrected-document'));
  return branchQuantityFields.map(([key,id])=>[key,correction?'corrected-'+key:id]);
}

function branchQuantityProblem(fields=activeBranchQuantityFields()){
  for(const [key,id] of fields){
    const input=document.getElementById(id);
    if(!input||!input.validity.valid)return {input,key,invalid:true};
    if(input.value===''&&data[key+'_final']==null)return {input,key,invalid:false};
  }
  return null;
}

// Keep the saved value visible even when a colleague clears the field to reuse it.
function normalizeBranchQuantity(key,input){
  if(input.value===''&&!input.validity.badInput&&data[key+'_final']!=null){
    input.value=String(data[key+'_final']);
    input.dataset.reused='1'; // Preserve the existing API omission semantics for a cleared field.
  }
  updateBranchQuantityOrigin(key,input);
}
function updateBranchQuantityOrigin(key,input){
  const saved=data[key+'_final'];
  const origin=document.getElementById(input.id+'-origin');
  if(!origin)return;
  input.placeholder=saved==null?'未填':'沿用 '+saved;
  const value=input.value===''&&!input.validity.badInput?saved:input.valueAsNumber;
  const same=Number.isFinite(value)&&value===saved;
  origin.classList.toggle('branch-origin-saved',same);
  origin.textContent=same?'✓ 沿用原紀錄':value==null?'尚未填寫':Number.isFinite(value)&&input.validity.valid?(saved==null?'已填寫，請核對':'已調整，請核對'):'請填有效數量';
}
function updateBranchQuantityWarning(key,input){
  const baseline=data.quantity_history?.[key];
  const value=input.value===''?data[key+'_final']:input.valueAsNumber;
  const warning=document.getElementById(input.id+'-warning');
  const outside=baseline&&value!=null&&(value<baseline.min||value>baseline.max);
  warning.textContent=outside?'與平常數量不同，請核對。':'';
  return Boolean(outside);
}

function initBranchQuantityReview(fields){
  const review=document.getElementById('quantityReview');
  const signing=document.getElementById('branchSigningStep');
  confirmedBranchQuantities=null;
  function updateMissing(){
    const missing=fields.some(([key,id])=>{
      const input=document.getElementById(id);
      return input.value===''&&!input.validity.badInput&&data[key+'_final']==null;
    });
    document.getElementById('quantityMissingNotice').hidden=!missing;
  }
  bindQuantityZeros(work);
  for(const [key,id] of fields){
    const input=document.getElementById(id);
    const origin=document.createElement('small');
    origin.id=id+'-origin';origin.className='branch-quantity-origin';origin.setAttribute('aria-live','polite');
    input.insertAdjacentElement('afterend',origin);
    input.setAttribute('aria-describedby',input.getAttribute('aria-describedby')+' '+origin.id);
    input.addEventListener('blur',()=>{normalizeBranchQuantity(key,input);updateBranchQuantityWarning(key,input);updateMissing();syncBranchSignDock()});
    input.addEventListener('input',()=>{
      delete input.dataset.reused;
      updateBranchQuantityOrigin(key,input);
      confirmedBranchQuantities=null;
      review.hidden=true;
      signing.hidden=true;
      clearSig();
      updateBranchQuantityWarning(key,input);
      updateMissing();
      syncBranchSignDock();
    });
    updateBranchQuantityOrigin(key,input);
    updateBranchQuantityWarning(key,input);
  }
  updateMissing();
}

// The one explicit confirmation snapshots the four effective quantities.
// Editing a number invalidates this snapshot and clears any prior signature.
function confirmBranchQuantityReview(){
  const fields=activeBranchQuantityFields();
  const problem=branchQuantityProblem(fields);
  if(problem){
    if(problem.input){
      problem.input.scrollIntoView({block:'center'});
      problem.input.focus({preventScroll:true});
      if(problem.invalid)problem.input.reportValidity();
    }
    return false;
  }
  for(const [key,id] of fields)normalizeBranchQuantity(key,document.getElementById(id));
  const entered=readBranchQuantities(fields);
  if(!entered)return false;
  const review=document.getElementById('quantityReview');
  const signing=document.getElementById('branchSigningStep');
  const correction=Boolean(document.getElementById('corrected-document'));
  const values={},warnings=[];
  for(const [key,id] of fields){
    const current=data[key+'_final']??null;
    const value=entered[key]??current;
    if(value==null)return false;
    values[key]=value;
    review.querySelector(`[data-review="${key}"]`).textContent=correction&&value!==current
      ?quantityDisplay(key,current)+' → '+quantityDisplay(key,value)
      :quantityDisplay(key,value);
    if(updateBranchQuantityWarning(key,document.getElementById(id)))warnings.push(deliveryQuantityFields[key].label);
  }
  document.getElementById('quantityReviewWarnings').textContent=warnings.length
    ?`與平常數量不同，請核對：${warnings.join('、')}。`:'';
  confirmedBranchQuantities=values;
  review.hidden=false;
  signing.hidden=false;
  updateBranchSigningReady();
  syncBranchSignDock();
  if(!focusBranchSigningReason()){
    signing.scrollIntoView({block:'start'});
    document.getElementById('signer')?.focus({preventScroll:true});
  }
  return true;
}

function reviewedBranchQuantities(fields){
  if(!confirmedBranchQuantities)return null;
  const entered=readBranchQuantities(fields);
  return entered&&fields.every(([key])=>
    confirmedBranchQuantities[key]!=null&&
    (entered[key]??data[key+'_final']??null)===confirmedBranchQuantities[key])?entered:null;
}
