import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const html=readFileSync(new URL('../app/static/index.html',import.meta.url),'utf8');
const code=html.slice(html.indexOf('let archiveRows='),html.indexOf('function initHistory(){'));
const elements=new Map();
function el(id){if(!elements.has(id))elements.set(id,{value:'',innerHTML:'',textContent:'',disabled:false,addEventListener(){},replaceChildren(){this.innerHTML=''}});return elements.get(id)}
const check={dataset:{archiveIndex:'0'},checked:true};
let archived=false;const calls=[];
const ctx={document:{getElementById:el,querySelectorAll:()=>[check]},me:{role:'ADMIN'},
  URLSearchParams,fmtDateTime:x=>x,alert(){},prompt:()=> '歷史紙本已核對',confirm:()=>true,
  api:async(url,opts)=>{calls.push([url,opts]);if(opts){archived=JSON.parse(opts.body).action==='archive';return {changed:1}}return [{daily_route_id:71,driver_id:10,service_date:'2026-12-10',route_code:'3',driver_name:'<測試司機>',completed:4,total:10,archived:archived?1:0,reason:'紙本核對'}]}};
el('archiveRoute').value='3';el('archiveState').value='pending';
vm.createContext(ctx);vm.runInContext(code,ctx);
await ctx.loadDriverArchives();
assert.match(calls[0][0],/route=3/);assert.match(el('archiveResults').innerHTML,/&lt;測試司機&gt;/);
assert.match(el('archiveResults').innerHTML,/4 \/ 10/);
await ctx.changeDriverArchives();
assert.deepEqual(JSON.parse(calls.find(x=>x[1])[1].body),{action:'archive',reason:'歷史紙本已核對',segments:[{daily_route_id:71,driver_id:10}]});
assert.equal(el('archiveResults').innerHTML,'');
el('archiveState').value='archived';await ctx.loadDriverArchives();
assert.match(el('archiveResults').innerHTML,/已封存/);
await ctx.changeDriverArchives();
assert.equal(JSON.parse(calls.filter(x=>x[1]).at(-1)[1].body).action,'restore');
assert.equal(archived,false);
console.log('Historical driver archive UI: PASS');
