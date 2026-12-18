import assert from 'node:assert/strict';
import {mkdirSync,readFileSync} from 'node:fs';
import {chromium,devices} from 'playwright';

const assets=new URL('../app/static/',import.meta.url);
mkdirSync('browser-artifacts',{recursive:true});
const browser=await chromium.launch();
try{
  for(const width of [320,360,375,390,412,1280]){
    const mobile=width!==1280;
    const page=await browser.newPage({
      ...devices[mobile?'Pixel 7':'Desktop Chrome'],viewport:{width,height:900}
    });
    let prefill,prefillSecond,waiting=true;
    const saved=[],errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('dialog',dialog=>dialog.accept());
    await page.addInitScript(()=>sessionStorage.setItem('driver_session_token','synthetic'));
    await page.route('**/*',async route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==='/driver')return route.fulfill({contentType:'text/html',body:readFileSync(new URL('driver.html',assets),'utf8')});
      if(path.startsWith('/static/')&&/\.(js|css)$/.test(path))return route.fulfill({path:new URL(path.slice(8),assets).pathname});
      if(path==='/api/driver/today')return route.fulfill({json:[
        {id:1,route_code:'1',branch_name:'今日甲館',status:waiting?'WAITING_BRANCH':'LATE_BRANCH_PENDING',outbound_final:13},
        {id:2,route_code:'4',branch_name:'跨線乙館',status:'WAITING_DRIVER',is_support:1}
      ]});
      if(path==='/api/driver/tomorrow-prefill')return route.fulfill({json:{service_date:'2026-12-09',
        rows:[{id:3,route_code:'4',branch_name:'明日丙館',outbound_final:prefill??null},{id:4,route_code:'4',branch_name:'明日丁館',outbound_final:prefillSecond??null}]}});
      if(path==='/api/driver/deliveries/4/tomorrow-prefill'){
        prefillSecond=route.request().postDataJSON().qty;
        saved.push(prefillSecond);
        return route.fulfill({json:{ok:true,qty:prefillSecond,service_date:'2026-12-09'}});
      }
      if(path==='/api/driver/deliveries/3/tomorrow-prefill'){
        assert.equal(route.request().method(),'PATCH');
        prefill=route.request().postDataJSON().qty;
        saved.push(prefill);
        return route.fulfill({json:{ok:true,qty:prefill,service_date:'2026-12-09'}});
      }
      if(path==='/api/driver/deliveries/1/defer-branch-sign'){
        assert.equal(route.request().method(),'POST');
        waiting=false;
        return route.fulfill({json:{ok:true}});
      }
      if(path.startsWith('/api/driver/'))return route.fulfill({json:[]});
      return route.abort();
    });
    await page.goto('https://fixture.invalid/driver');
    await page.addStyleTag({content:'html{font-size:150%} body{-webkit-text-size-adjust:150%;text-size-adjust:150%}'});
    const nav=page.getByRole('navigation',{name:'配送日期'});
    const today=nav.getByRole('button',{name:'今日配送'});
    const tomorrow=nav.getByRole('button',{name:'填寫明日數量'});
    const overflow=()=>page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
    await page.getByText('倉庫送出數量已完成，等待分館簽收。',{exact:true}).waitFor();
    assert.equal(await today.getAttribute('aria-pressed'),'true');
    assert.equal(await page.locator('#tomorrowPrefill').isVisible(),false);
    assert.equal(await overflow(),false);
    const field=page.locator('#o1');
    const label=page.locator('label[for="o1"]');
    assert.equal((await label.textContent()).trim(),'圖書－倉庫送出（箱）');
    assert.ok((await label.boundingBox()).y<(await field.boundingBox()).y);
    const textLines=await label.evaluate(el=>{
      const range=document.createRange();
      range.selectNodeContents(el);
      return [...range.getClientRects()].length;
    });
    assert.ok(textLines<=3,`${width}px: formal label wraps into ${textLines} lines`);
    assert.equal(await page.getByText('只填箱數，不是公文數量或書本冊數',{exact:false}).count(),0);
    await page.getByRole('region',{name:'跨線支援'}).getByText('跨線乙館').waitFor();
    if([320,390,1280].includes(width))await page.screenshot({path:`browser-artifacts/issue65-${width}-today.png`,fullPage:true});
    await tomorrow.click();
    // The current driver page uses a Taiwan-localized date and weekday,
    // rather than the retired ISO-date-only heading.
    const reminder=page.locator('#tomorrowPrefill .driver-date-reminder');
    await reminder.waitFor();
    const dateLabel=await reminder.locator('strong').textContent();
    assert.match(dateLabel,/12(?:月|\/)9(?:日)?/);
    assert.match(dateLabel,/星期三/);
    await reminder.getByText('不是今天的數量。',{exact:false}).waitFor();
    assert.equal(await page.locator('#list').isVisible(),false);
    assert.equal(await tomorrow.getAttribute('aria-pressed'),'true');
    assert.equal(await overflow(),false);
    await page.locator('#tomorrowQty4').fill('7');
    await page.locator('[data-zero-for="tomorrowQty3"]').click();
    await page.locator('.driver-tomorrow-stop').filter({has:page.locator('#tomorrowQty3')}).getByRole('button',{name:'儲存明日數量'}).click();
    await page.locator('#tomorrowSaved3').filter({hasText:'已儲存：0 箱'}).waitFor();
    assert.equal(await page.locator('#tomorrowQty4').inputValue(),'7');
    await page.getByRole('button',{name:'儲存明日數量'}).click();
    await page.locator('#tomorrowSaved4').filter({hasText:'已儲存：7 箱'}).waitFor();
    assert.deepEqual(saved,[0,7]);
    if([320,390,1280].includes(width))await page.screenshot({path:`browser-artifacts/issue65-${width}-tomorrow.png`,fullPage:true});
    await today.click();
    assert.equal(await page.locator('#tomorrowPrefill').isVisible(),false);
    await page.getByRole('button',{name:'本站運送完成・分館稍後補簽',exact:true}).click();
    await page.locator('#i1').waitFor();
    assert.equal(await field.count(),0);
    assert.deepEqual(errors,[]);
    await page.close();
    console.log(`${width}px with 150% text PASS`);
  }
}finally{await browser.close()}


// Driver history and large status/date regression.
await import("./driver_history_browser.mjs");
