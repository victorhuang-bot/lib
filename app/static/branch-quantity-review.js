function branchQuantityMarkup(correction=false, late=false) {
  const fields=branchQuantityFields.map(([key,id])=>[key,correction?'corrected-'+key:id]);
  const draft=correction?data.office_quantity_draft?.quantities:null;
  return `${quantityGroupsMarkup(key=>{
    const id=fields.find(([field])=>field===key)[1];
    const current=data[key+'_final'];
    const source=draft?.[key]!=null?'總館建議更正':data.quantity_sources?.[key]??(current!=null?'既有配送紀錄':'');
    return quantityFieldMarkup(key,id,correction?(draft?.[key]??current):current,current,source,!correction&&!late&&key==='outbound'&&current!=null,deliveryQuantityFields[key].kind!=='book-box');
  },group=>`<label class="quantity-check"><input type="checkbox" data-quantity-check="${group.id}"> 已核對${group.title}的數量</label>`,true)}
  <p class="muted">四項數量皆須填妥才能簽名；已填的數量可沿用，沒有收送請填 0。</p>
  <p id="quantityMissingNotice" class="notice" role="status" hidden>尚有數量未填，沒有收送請填 0，填妥後才能簽名。</p>
  <button id="showQuantityReview" class="btn" type="button" disabled>查看四項數量對照</button>
  <section id="quantityReview" class="quantity-review" hidden>
    <table>
      <caption>簽名前核對四項數量</caption>
      <thead><tr>${deliveryQuantityGroups.map(group=>
        `<th scope="col" class="quantity-review-direction quantity-${group.id}">${group.arrow} ${group.title}</th>`
      ).join('')}</tr></thead>
      <tbody>${[0,1].map(index=>`<tr>${deliveryQuantityGroups.map(group=>{
        const key=group.fields[index];
        return `<td>${quantityReadoutMarkup(key,`<strong data-review="${key}"></strong>`)}</td>`;
      }).join('')}</tr>`).join('')}</tbody>
    </table>
    <p id="quantityReviewWarnings" class="quantity-warning" role="status"></p>
    <div class="toolbar">
      <button id="confirmQuantityReview" class="btn" type="button">確認四項數量並開放簽名</button>
      <button id="editQuantityReview" class="btn alt" type="button">返回修改</button>
    </div>
  </section>`;
}

function initBranchQuantityReview(fields, correction=false) {
  const show=document.getElementById('showQuantityReview');
  const review=document.getElementById('quantityReview');
  const confirm=document.getElementById('confirmQuantityReview');
  const signing=document.getElementById('branchSigningStep');
  const checks=[...work.querySelectorAll('[data-quantity-check]')];
  const current=key=>data[key+'_final']??null;
  const inputs=fields.map(([key,id])=>[key,document.getElementById(id)]);
  let displayed=null;
  confirmedBranchQuantities=null;

  function updateChecks(){
    const missing=inputs.some(([key,input])=>input.value===''&&current(key)==null);
    show.disabled=missing||!checks.every(check=>check.checked);
    document.getElementById('quantityMissingNotice').hidden=!missing;
  }
  function closeReview(){
    displayed=null;
    confirmedBranchQuantities=null;
    review.hidden=true;
    confirm.disabled=false;
    signing.hidden=true;
    clearSig();
  }
  function updateWarning(key,input){
    const baseline=data.quantity_history?.[key];
    const value=input.value===''?current(key):input.valueAsNumber;
    const warning=document.getElementById(input.id+'-warning');
    const outside=baseline&&value!=null&&(value<baseline.min||value>baseline.max);
    warning.textContent=outside?`以往紀錄：${baseline.min}–${baseline.max}，請核對。`:'';
    return Boolean(outside);
  }

  bindQuantityZeros(work);
  for(const [key,input] of inputs){
    const group=deliveryQuantityGroups.find(item=>item.fields.includes(key));
    input.addEventListener('input',()=>{
      checks.find(check=>check.dataset.quantityCheck===group.id).checked=false;
      updateWarning(key,input);
      closeReview();
      updateChecks();
    });
    updateWarning(key,input);
  }
  for(const check of checks)check.addEventListener('change',()=>{
    if(!check.checked)closeReview();
    updateChecks();
  });
  updateChecks();
  show.addEventListener('click',()=>{
    if(show.disabled)return;
    const entered=readBranchQuantities(fields);
    if(!entered)return;
    if(fields.some(([key])=>(entered[key]??current(key))==null)){
      alert('請核實四項收送數量，沒有請填 0');return;
    }
    const warnings=[];
    displayed={};
    for(const [key,input] of inputs){
      const value=entered[key]??current(key);
      displayed[key]=value;
      const cell=review.querySelector(`[data-review="${key}"]`);
      cell.textContent=correction&&value!==current(key)
        ?quantityDisplay(key,current(key))+' → '+quantityDisplay(key,value)
        :quantityDisplay(key,value);
      if(updateWarning(key,input))warnings.push(deliveryQuantityFields[key].label);
    }
    document.getElementById('quantityReviewWarnings').textContent=warnings.length
      ?`請再次核對：${warnings.join('、')}。確認實際數量正確即可繼續。`:'';
    review.hidden=false;
    confirm.focus();
  });
  confirm.addEventListener('click',()=>{
    if(!displayed||show.disabled)return;
    confirmedBranchQuantities=displayed;
    confirm.disabled=true;
    signing.hidden=false;
    updateBranchSigningReady();
    document.getElementById('signer').focus();
    signing.scrollIntoView({block:'nearest'});
  });
  document.getElementById('editQuantityReview').addEventListener('click',()=>{
    closeReview();
    checks.forEach(check=>{check.checked=false});
    updateChecks();
    work.querySelector('.quantity-group input[type="number"]').focus();
  });
}

function reviewedBranchQuantities(fields){
  if(!confirmedBranchQuantities)return null;
  const entered=readBranchQuantities(fields);
  return entered&&fields.every(([key])=>
    confirmedBranchQuantities[key]!=null&&
    (entered[key]??data[key+'_final']??null)===confirmedBranchQuantities[key])?entered:null;
}
