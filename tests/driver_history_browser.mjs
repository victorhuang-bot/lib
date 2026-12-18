import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chromium} from 'playwright';
const assets=new URL('../app/static/',import.meta.url);
const browser=await chromium.launch(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH,args:['--no-sandbox']}:{});
const rows=[
 {id:1,service_date:'2026-12-18',route_code:'3',branch_name:'松山車站',status:'WAITING_DRIVER_RECONFIRM',document_final:0,document_return_final:1,outbound_final:3,inbound_final:4},
 {id:2,service_date:'2026-12-18',route_code:'3',branch_name:'松山分館',status:'STOP_COMPLETED',document_final:0,document_return_final:null,outbound_final:4,inbound_final:5}
];
try{
 for(const width of [320,375,390,1280]){
  const page=await browser.newPage({viewport:{width,height:900}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>sessionStorage.setItem('driver_session_token','synthetic'));
  await page.route('**/*',async route=>{
   const url=new URL(route.request().url());
   if(url.pathname==='/driver')return route.fulfill({contentType:'text/html',body:readFileSync(new URL('driver.html',assets),'utf8')});
   if(url.pathname.startsWith('/static/')&&/\.(js|css)$/.test(url.pathname))return route.fulfill({path:new URL(url.pathname.slice(8),assets).pathname});
   if(url.pathname==='/api/driver/today')return route.fulfill({json:rows});
   if(url.pathname==='/api/driver/history'){
    assert.equal(route.request().method(),'GET');
    const month=url.searchParams.get('month')||'2026-12';
    const records=month==='2026-12'?rows:[];
    return route.fulfill({json:{month,months:Array.from({length:12},(_,i)=>'2026-'+String(12-i).padStart(2,'0')),total:records.length,records}});
   }
   if(url.pathname.startsWith('/api/driver/'))return route.fulfill({json:[]});
   return route.abort();
  });
  await page.goto('https://fixture.invalid/driver');
  await page.locator('#list .driver-completed-stop').first().waitFor();
  const summary=page.locator('#list .driver-completed-stop summary').first();
  assert.equal(await summary.locator('.driver-stop-date').textContent(),'2026-12-18');
  assert.equal(await summary.locator('.driver-stop-status').textContent(),'數量更正待確認');
  assert.ok(await summary.locator('.driver-stop-date').evaluate(e=>parseFloat(getComputedStyle(e).fontSize)>=22));
  assert.ok(await summary.locator('.driver-stop-status').evaluate(e=>parseFloat(getComputedStyle(e).fontSize)>=24));
  const noOverflow=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
  assert.ok(await noOverflow(),width+' today');
  await page.getByRole('button',{name:'歷史配送紀錄'}).click();
  const history=page.locator('#driverHistory');
  await history.locator('.driver-history-stop').first().waitFor();
  assert.equal(await page.locator('#list').isVisible(),false);
  assert.equal(await history.locator('option').count(),12);
  await history.locator('summary').last().click();
  await history.getByText('未填寫',{exact:true}).waitFor();
  assert.equal(await history.locator('input,canvas').count(),0);
  assert.equal(await history.getByRole('button',{name:'更新紀錄'}).count(),1);
  assert.ok(await noOverflow(),width+' history');
  await history.locator('select').selectOption('2026-01');
  await history.getByText('本月沒有配送紀錄。').waitFor();
  await page.getByRole('button',{name:'今日配送'}).click();
  assert.equal(await history.isVisible(),false);
  assert.equal(await page.locator('#list').isVisible(),true);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width+'px PASS');
 }
}finally{await browser.close()}
