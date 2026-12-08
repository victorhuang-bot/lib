const deliveryQuantityGroups = [
  {id:'received', title:'我收到的', arrow:'↓', direction:'送到分館', fields:['document','outbound']},
  {id:'sent', title:'我交出去的', arrow:'↑', direction:'分館交給司機', fields:['document_return','inbound']}
];
const deliveryQuantityFields = {
  document:{label:'公文－總館送出', help:'總館送到分館的公文', kind:'公文'},
  document_return:{label:'公文－分館送出', help:'分館交給司機帶回的公文', kind:'公文'},
  outbound:{label:'圖書－倉庫送出', help:'倉庫送到分館的圖書，請填箱數，勿填冊數', kind:'圖書', unit:' 箱'},
  inbound:{label:'圖書－分館送出', help:'分館交給司機帶回的圖書，請填箱數，勿填冊數', kind:'圖書', unit:' 箱'}
};

function quantityDisplay(key, value) {
  return value == null ? '未填寫' : value + (deliveryQuantityFields[key].unit || '');
}

function quantityGroupsMarkup(renderField, renderFooter=()=>'', branchView=false) {
  return `<div class="delivery-quantities">${deliveryQuantityGroups.map(group=>`
    <section class="quantity-group quantity-${group.id}" data-direction="${group.id}">
      <h3><span aria-hidden="true">${group.arrow}</span> ${branchView?group.title:group.direction}</h3>
      ${branchView?`<p>${group.direction}</p>`:''}
      ${group.fields.map(key=>renderField(key,deliveryQuantityFields[key])).join('')}
      ${renderFooter(group)}
    </section>`).join('')}</div>`;
}

function quantityFieldMarkup(key, id, value, current, source, readOnly=false) {
  const {label,help}=deliveryQuantityFields[key];
  return `<div class="quantity-row">
    <div class="quantity-description">
      <label for="${id}">${label}</label>
      <small id="${id}-help">${help}</small>
      <small id="${id}-source">${source?('來源：'+source+'，請核對。'):''}
        ${current!=null?`目前紀錄：${quantityDisplay(key,current)}。`:''}
      </small>
      <small id="${id}-warning" class="quantity-warning" aria-live="polite"></small>
    </div>
    <div class="quantity-control">
      <input id="${id}" name="${key}" type="number" min="0" max="2147483647" step="1" inputmode="numeric"
        aria-describedby="${id}-help ${id}-source ${id}-warning" value="${value??''}"
        placeholder="未填" ${readOnly?'readonly':''}>
      ${readOnly?'':`<button type="button" class="btn alt quantity-zero" data-zero-for="${id}" aria-label="${label}，沒有，填 0">沒有，填 0</button>`}
    </div>
  </div>`;
}

function bindQuantityZeros(root) {
  for(const button of root.querySelectorAll('[data-zero-for]')){
    button.addEventListener('click',()=>{
      const input=document.getElementById(button.dataset.zeroFor);
      input.value='0';
      input.dispatchEvent(new Event('input',{bubbles:true}));
    });
  }
}
