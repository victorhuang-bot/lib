import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

// Exercise the actual office page functions with a synthetic API and isolated DOM.
const html=readFileSync(new URL('../app/static/index.html',import.meta.url),'utf8');
const code=html.slice(html.indexOf('function localToday(){'),html.indexOf('function driverSignaturesHtml('));
const finalCode=html.slice(html.indexOf('async function secretaryFinalSign(){'),html.indexOf('let monthlyRouteMobileData='));
const elements={};
function el(id){
  if(elements[id])return elements[id];
  const classes=new Set();
  return elements[id]={innerHTML:'',textContent:'',value:'',checked:false,dataset:{},width:650,height:180,
    classList:{add:c=>classes.add(c),contains:c=>classes.has(c),toggle:(c,v)=>v?classes.add(c):classes.delete(c)},
    getContext:()=>({clearRect(){}}),toDataURL:()=> 'data:image/png;base64,synthetic',scrollIntoView(){}};
}
const day='2026-12-16', today='2026-12-17';
const ready={id:6,code:6,total:4,completed:4,branch_signed:4,status:'DRIVER_SIGNED',can_office_sign:true,driver_signed_at:day+'T13:17:00+08:00'};
const pending={id:1,code:1,total:5,status:'ACTIVE',can_office_sign:false,office_sign_block_reason:'尚待司機完成路線簽名'};
let response={service_date:day,today,routes:[ready,pending],can_final_sign:false,report:null};
const calls=[], alerts=[];
const context={document:{getElementById:el},me:{role:'SECRETARY'},fmtDateTime:x=>x,
  setupCanvas(){},setTimeout:fn=>fn(),confirm:()=>true,alert:m=>alerts.push(m),
  api:async(url,options)=>{calls.push([url,options]);return options?{ok:true}:response}};
for(const id of ['routeReportDate','routeReportRoute','routeOfficeSignatureHost','routeDetailHost','secretarySignBox','routeSignStatus','routeReportTitle','routeReportReadonlyHint','routeSignReminder','dailyGrandTotal','reportLocked'])context[id]=el(id);
vm.createContext(context);
vm.runInContext(code+finalCode,context);
el('routeReportDate').value=day;
el('routeReportRoute').value='6';
await context.loadSignStatus();
assert.match(el('routeSignStatus').innerHTML,/總館補簽/);
assert.doesNotMatch(el('routeSignStatus').innerHTML,/尚待司機完成路線簽名/);
assert.equal(el('secretarySignBox').classList.contains('hidden'),true);
assert.match(calls.at(-1)[0],/service_date=2026-12-16$/);
await context.openOfficeRouteSign(6);
assert.match(el('routeOfficeSignatureHost').innerHTML,/2026-12-16.*第 6 線/);
assert.equal(el('officeRouteSig').dataset.date,day);
await context.submitOfficeRouteSign(6);
assert.equal(calls.find(([url,opt])=>opt&&url==='/api/routes/6/secretary-sign')?.[1].method,'POST');
response={...response,routes:[{...ready,can_office_sign:false,secretary_signed_at:today},{...pending,status:'DRIVER_SIGNED',secretary_signed_at:today}],can_final_sign:true};
await context.loadSignStatus();
assert.equal(el('secretarySignBox').classList.contains('hidden'),false);
assert.equal(el('secSig').dataset.date,day);
assert.match(el('finalSignTitle').textContent,/2026-12-16/);
await context.secretaryFinalSign();
assert.equal(JSON.parse(calls.find(([url,opt])=>opt&&url==='/api/secretary/final-sign')[1].body).service_date,day);
el('routeOfficePendingOnly').checked=true;
await context.loadSignStatus();
assert.match(el('routeSignStatus').innerHTML,/沒有路線紀錄/);
response={...response,can_final_sign:false,report:{status:'LOCKED',locked_at:today}};
await context.loadSignStatus();
assert.equal(el('secretarySignBox').classList.contains('hidden'),true);
assert.equal(el('secSig').dataset.date,'');
assert.match(el('reportLocked').innerHTML,/2026-12-16/);
console.log('Historical office signing UI: PASS');
