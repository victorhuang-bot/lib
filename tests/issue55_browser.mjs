import assert from 'node:assert/strict';
import {mkdirSync,readFileSync} from 'node:fs';
import {chromium,devices} from 'playwright';

const assets=new URL('../app/static/',import.meta.url);
const fixtures=[
  {id:1, route_code:'1', branch_name:'本線示範館', is_support:0},
  {id:2, route_code:'3', branch_name:'跨線支援示範甲館', is_support:1},
  {id:3, route_code:'6', branch_name:'跨線支援示範乙館', is_support:1},
].map(stop=>({...stop,status:'WAITING_DRIVER',document_final:3,outbound_final:12}));
const browser=await chromium.launch();
mkdirSync('browser-artifacts',{recursive:true});
try {
  for(const device of ['Desktop Chrome','iPhone 13']){
    const page=await browser.newPage(devices[device]);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(()=>sessionStorage.setItem('driver_session_token','fixture'));
    await page.route('**/*',async route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==='/driver')return route.fulfill({contentType:'text/html',body:readFileSync(new URL('driver.html',assets),'utf8')});
      if(path.startsWith('/static/')&&/\.(js|css)$/.test(path))return route.fulfill({path:new URL(path.slice(8),assets).pathname});
      if(path==='/api/driver/today')return route.fulfill({json:fixtures});
      if(path==='/api/driver/tomorrow-prefill')return route.fulfill({json:{service_date:'2026-12-05',rows:[]}});
      if(path.startsWith('/api/driver/'))return route.fulfill({json:[]});
      return route.abort();
    });
    await page.goto('https://fixture.invalid/driver');
    const support=page.getByRole('region',{name:'跨線支援'});
    const home=page.getByRole('region',{name:'本線任務'});
    await home.getByText('本線示範館',{exact:false}).waitFor();
    assert.equal(await support.locator('.route-task-title').count(),2);
    assert.deepEqual(await page.locator('.route-task-title .route-identity').evaluateAll(nodes=>
      nodes.map(node=>getComputedStyle(node).backgroundColor)),['rgb(23, 78, 166)','rgb(180, 83, 9)','rgb(8, 126, 139)']);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    await page.screenshot({path:'browser-artifacts/'+(device==='iPhone 13'?'mobile':'desktop')+'.png',fullPage:true});
    await page.getByRole('button',{name:'跨線支援',exact:true}).click();
    assert.equal(await home.count(),0);
    await page.locator('button:has(.route-identity[data-route="6"])').click();
    assert.equal(await support.locator('.route-task-title').count(),1);
    await support.getByText('跨線支援示範乙館',{exact:false}).waitFor();
    await page.getByRole('button',{name:'本線',exact:true}).click();
    await home.getByText('本線示範館',{exact:false}).waitFor();
    assert.equal(await support.count(),0);
    assert.deepEqual(errors,[]);
    let submitted;
    const officeSubmissions=[];
    await page.route('**/*',async route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==='/')return route.fulfill({contentType:'text/html',body:readFileSync(new URL('index.html',assets),'utf8')});
      if(path.startsWith('/static/')&&/\.(js|css)$/.test(path))return route.fulfill({path:new URL(path.slice(8),assets).pathname});
      if(path==='/api/auth/me')return route.fulfill({json:{user:{role:'SECRETARIAT',username:'測試秘書室'}}});
      if(path==='/api/emergency-dispatch')return route.fulfill({json:{
        service_date:'2026-12-04',drivers:[{id:2,name:'測試支援司機'}],reasons:['故障'],
        routes:[{id:41,code:'3',original_driver:'原線司機',history:[],
          stops:[{id:2,row_version:6,branch_name:'配送中示範館',status:'WAITING_BRANCH',eligible:true}]}]
      }});
      if(path==='/api/emergency-dispatch/41'){
        submitted=route.request().postDataJSON();
        return route.fulfill({json:{reassigned:1}});
      }
      if(path==='/api/office-driver-info'){
        const day=new URL(route.request().url()).searchParams.get('service_date')||'2026-12-07';
        return route.fulfill({json:{service_date:day,today:'2026-12-07',stops:[
          {id:4670,route_code:'3',branch_code:'C01',branch_name:'總館',status:'WAITING_DRIVER',
            row_version:5,owner_name:'測試司機',quantities:{document:0,document_return:null,outbound:39,inbound:null},
            eligible:true,note:'',draft:null},
          {id:4671,route_code:'3',branch_code:'C01M',branch_name:'視聽室',status:'WAITING_DRIVER',
            row_version:6,owner_name:'測試司機',quantities:{document:0,document_return:null,outbound:1,inbound:null},
            eligible:true,note:'',draft:null}
        ]}});
      }
      if(path.startsWith('/api/office-driver-info/')){
        officeSubmissions.push(route.request().postDataJSON());
        return route.fulfill({json:{ok:true}});
      }
      if(path==='/api/dashboard/today')return route.fulfill({json:{routes:[],total:0,completed:0}});
      if(path.startsWith('/api/'))return route.fulfill({json:[]});
      return route.abort();
    });
    await page.goto('https://fixture.invalid/');
    await page.getByRole('button',{name:'緊急調度',exact:true}).click();
    const dialog=page.getByRole('dialog');
    await dialog.getByLabel('調度範圍').selectOption('remaining');
    await dialog.getByLabel('接手司機').selectOption('2');
    await dialog.getByLabel('已與原責任人確認配送中站點及實物交接').check();
    await dialog.getByRole('button',{name:'送出調度'}).click();
    await dialog.getByText('已調度 1 站。').waitFor();
    assert.deepEqual(submitted,{mode:'remaining',driver_id:2,reason:'故障',note:'',confirm_started:true,versions:{2:6}});
    await dialog.getByRole('button',{name:'關閉'}).click();
    page.on('dialog', prompt=>prompt.accept());
    await page.getByRole('button',{name:'代填司機配送資訊',exact:true}).click();
    const office=page.locator('#officeDriverInfoDialog');
    await office.getByLabel('代填原因').fill('核實司機配送資料');
    await office.getByRole('spinbutton',{name:'圖書－倉庫送出',exact:true}).fill('39');
    await office.getByRole('button',{name:'暫存代填'}).click();
    await office.getByText('已暫存，簽收狀態未變更。').waitFor();
    assert.equal(officeSubmissions[0].mode,'draft');
    assert.equal('inbound' in officeSubmissions[0],false);
    await office.getByLabel('配送日期').fill('2026-12-04');
    await office.getByRole('button',{name:'送出並開放歷史補簽'}).waitFor();
    await office.locator('#officeDriverStop').selectOption('4671');
    await office.getByLabel('代填原因').fill('歷史配送補填');
    await office.getByRole('spinbutton',{name:'圖書－分館送出',exact:true}).fill('0');
    await office.getByRole('button',{name:'送出並開放歷史補簽'}).click();
    await office.getByText('已開放分館簽收，後續由責任司機確認。').waitFor();
    assert.equal(officeSubmissions[1].inbound,0);
    assert.equal(officeSubmissions[1].row_version,6);
    assert.equal(officeSubmissions[1].service_date,'2026-12-04');
    assert.equal('signature' in officeSubmissions[1],false);
    await page.screenshot({path:'browser-artifacts/office-'+(device==='iPhone 13'?'mobile':'desktop')+'.png'});
    console.log(device+' dispatch PASS');
    await page.close();
  }
} finally {
  await browser.close();
}

await import("./issue65_browser.mjs");
