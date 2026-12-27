import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chromium} from 'playwright';
const assets=new URL('../app/static/',import.meta.url);
const browser=await chromium.launch();
try{
 for(const width of [320,390,1280]){
  const page=await browser.newPage({viewport:{width,height:900}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
  let reserved=false;
  const future='2026-12-29', today='2026-12-27';
  const stops=[{delivery_id:91,daily_route_id:41,route_code:'2',branch_name:'預約甲館',current_driver_name:'原司機',service_date:future},
    {delivery_id:92,daily_route_id:41,route_code:'2',branch_name:'預約乙館',current_driver_name:'原司機',service_date:future}];
  await page.addInitScript(()=>sessionStorage.setItem('driver_session_token','synthetic'));
  await page.route('**/*',async route=>{
   const url=new URL(route.request().url());
   if(url.pathname==='/driver')return route.fulfill({contentType:'text/html',body:readFileSync(new URL('driver.html',assets),'utf8')});
   if(url.pathname.startsWith('/static/')&&/\.(js|css)$/.test(url.pathname))return route.fulfill({path:new URL(url.pathname.slice(8),assets).pathname});
   if(url.pathname==='/api/driver/today')return route.fulfill({json:[
     {id:1,route_code:'1',branch_name:'今日甲館',status:'WAITING_DRIVER',service_date:today,historical:false},
     {id:2,route_code:'3',branch_name:'歷史丙館',status:'WAITING_DRIVER_RECONFIRM',service_date:'2026-12-10',historical:true,is_support:1}
   ]});
   if(url.pathname==='/api/driver/claim-reservations')return route.fulfill({json:{today,max_date:'2027-01-10',reservations:reserved?[{daily_route_id:41,route_code:'2',service_date:future,can_cancel:true,stops:stops.map(x=>({id:x.delivery_id,name:x.branch_name}))}]:[]}});
   if(url.pathname==='/api/driver/claim-options'){
     assert.equal(url.searchParams.get('service_date'),future);return route.fulfill({json:stops});
   }
   if(url.pathname==='/api/driver/claim-stations'){
     assert.deepEqual(route.request().postDataJSON(),{service_date:future,scope:'all',daily_route_id:41,start_delivery_id:91,expected_delivery_ids:[91,92]});
     reserved=true;return route.fulfill({json:{ok:true,reassigned:2,reserved:true}});
   }
   if(url.pathname==='/api/driver/claim-reservations/41/cancel'){
     assert.deepEqual(route.request().postDataJSON(),{delivery_ids:[91,92]});
     reserved=false;return route.fulfill({json:{ok:true,cancelled:2}});
   }
   if(url.pathname.startsWith('/api/driver/'))return route.fulfill({json:[]});
   return route.abort();
  });
  await page.goto('https://fixture.invalid/driver');
  await page.getByText('今日甲館').waitFor();
  assert.equal(await page.getByText('歷史丙館').count(),0);
  assert.equal(await page.locator('#routeSwitcher [data-route="3"]').count(),0);
  await page.getByRole('button',{name:/歷史待處理/}).click();
  await page.getByText('歷史丙館').waitFor();
  assert.equal(await page.getByText('今日甲館').count(),0);
  assert.equal(await page.locator('#routeSwitcher [data-route="3"]').count(),1);
  await page.getByRole('button',{name:/今日配送/}).click();
  await page.locator('#o1').fill('7');\n  await page.getByRole('button',{name:'自主接手／預約'}).click();
  const dialog=page.getByRole('dialog',{name:'自主接手與預約'});
  await dialog.locator('#claimDate').fill(future);
  await dialog.getByRole('button',{name:'選擇路線'}).click();
  await dialog.getByRole('button',{name:'2 線'}).click();
  await dialog.getByRole('button',{name:'整條路線'}).click();
  await dialog.getByRole('button',{name:'確認預約接手'}).click();
  await dialog.getByText('2026-12-29｜2 線｜2 站',{exact:true}).waitFor();
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await dialog.getByRole('button',{name:'取消預約'}).click();
  await dialog.getByText('目前沒有本人預約。').waitFor();
  assert.equal(reserved,false);
  await dialog.getByRole('button',{name:'關閉'}).click();\n  assert.equal(await page.locator('#o1').inputValue(),'7','Future reservation must not discard unsaved today quantities');
  assert.deepEqual(errors,[]);
  await page.close();console.log(width+'px reservation and history view PASS');
 }
}finally{await browser.close()}
