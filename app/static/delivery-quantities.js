const deliveryQuantityGroups = [
  {id:'received', title:'我收到的', arrow:'↓', direction:'送到分館', fields:['document','outbound']},
  {id:'sent', title:'我交給司機的', arrow:'↑', direction:'分館交給司機', fields:['document_return','inbound']}
];
const deliveryQuantityFields = {
  document:{label:'公文－總館送出', help:'總館送到分館的公文', kind:'document'},
  document_return:{label:'公文－分館送出', help:'分館交給司機帶回的公文', kind:'document'},
  outbound:{label:'圖書－倉庫送出', help:'倉庫送到分館的圖書', kind:'book-box', unit:' 箱'},
  inbound:{label:'圖書－分館送出', help:'分館交給司機帶回的圖書', kind:'book-box', unit:' 箱'}
};

const deliveryQuantityItems = {
  document:{
    title:'公文',
    prompt:'此處不要填圖書箱數',
    zero:'沒有公文，填0',
    icon:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>'
  },
  'book-box':{
    title:'圖書箱',
    prompt:'只填箱數，不是公文數量或書本冊數',
    zero:'沒有圖書箱，填0',
    icon:'<path d="m12 3 9 4.5v9L12 21l-9-4.5v-9L12 3ZM3 7.5l9 4.5 9-4.5M12 12v9M7.5 5.25l9 4.5"/>'
  }
};

function quantityCardMarkup(key, content, className='') {
  const {kind}=deliveryQuantityFields[key];
  const {title,icon}=deliveryQuantityItems[kind];
  return `<div class="quantity-card ${className}" data-quantity-key="${key}" data-item-kind="${kind}">
    <div class="quantity-item-heading">
      <svg data-item-icon="${kind}" aria-hidden="true" viewBox="0 0 24 24" width="32" height="32"
        fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${icon}</svg>
      <strong>${title}</strong>
    </div>
    ${content}
  </div>`;
}

function quantityReadoutMarkup(key, valueMarkup) {
  const {label}=deliveryQuantityFields[key];
  return quantityCardMarkup(key,`<div class="quantity-readout">
    <span>${label}</span>${valueMarkup}
  </div>`);
}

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

function quantityFieldMarkup(key, id, value, current, source, readOnly=false, showPrompt=true) {
  const {label,help,kind}=deliveryQuantityFields[key];
  const {prompt,zero}=deliveryQuantityItems[kind];
  return quantityCardMarkup(key,`<div class="quantity-row">
    <div class="quantity-description">
      <label for="${id}">${label}</label>
      <small>${help}</small>
      ${showPrompt?`<small id="${id}-help" class="quantity-item-prompt">${prompt}。</small>`:''}
      <small id="${id}-source">${source?('來源：'+source+'，請核對。'):''}
        ${current!=null?`目前紀錄：${quantityDisplay(key,current)}。`:''}
      </small>
      <small id="${id}-warning" class="quantity-warning" aria-live="polite"></small>
    </div>
    <div class="quantity-control">
      <input id="${id}" name="${key}" type="number" min="0" max="2147483647" step="1" inputmode="numeric"
        aria-describedby="${showPrompt?id+'-help ':''}${id}-source ${id}-warning" value="${value??''}"
        placeholder="未填" ${readOnly?'readonly':''}>
      ${readOnly?'':`<button type="button" class="btn alt quantity-zero" data-zero-for="${id}" aria-label="${label}，${zero}">${zero}</button>`}
    </div>
  </div>`);
}

function driverQuantityFieldMarkup(key,id,value) {
  const {label,kind,unit}=deliveryQuantityFields[key];
  const {zero}=deliveryQuantityItems[kind];
  return quantityCardMarkup(key,`<div class="driver-quantity-field">
    <label for="${id}">${label}${unit?'（箱）':''}</label>
    <input id="${id}" name="${key}" type="number" min="0" max="2147483647" step="1"
      inputmode="numeric" value="${value??''}" placeholder="未填">
    <button type="button" class="btn alt quantity-zero" data-zero-for="${id}"
      aria-label="${label}，${zero}">${zero}</button>
  </div>`);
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
