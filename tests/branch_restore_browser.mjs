import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chromium} from 'playwright';
const browser=await chromium.launch();
try {
  const page=await browser.newPage({viewport:{width:375,height:800}});
  await page.setContent('<section id="branchSigners"><input id="showInactiveSigners" type="checkbox" onchange="loadBranchSigners()"><div id="branchSignerMessage"></div><div id="branchSignerList"></div></section><select id="signer"></select>');
  await page.addScriptTag({content:`
     const roster=[{id:17,name:'復原測試',active:0}];
     window.changes=[];
     async function bapi(path,opts={}){
       if(opts.method==='PATCH'){
         const payload=JSON.parse(opts.body);changes.push({path,payload});
         roster[0].active=Number(payload.active);return roster[0];
       }
       return roster.filter(r=>r.active||path.endsWith('true'));
     }
     async function refreshBranchSigningChoices(){
       document.getElementById('signer').replaceChildren(...roster.filter(r=>r.active).map(r=>new Option(r.name,r.id)));
     }
  `});
  await page.addScriptTag({content:readFileSync(new URL('../app/static/branch-signers.js',import.meta.url),'utf8')});
  await page.evaluate(()=>loadBranchSigners());
  assert.equal(await page.locator('#signer option').count(),0);
  await page.locator('#showInactiveSigners').check();
  await page.getByRole('button',{name:'恢復啟用'}).waitFor();
  page.on('dialog',d=>d.accept());
  await page.getByRole('button',{name:'恢復啟用'}).click();
  await page.getByRole('button',{name:'停用',exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>changes),[{path:'/api/branch-session/signers/17',payload:{active:true}}]);
  assert.equal(await page.locator('#signer option').getAttribute('value'),'17');
  console.log('Branch signer restore PASS');
}finally{await browser.close()}
