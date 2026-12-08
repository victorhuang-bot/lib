import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdirSync} from 'node:fs';
import {createInterface} from 'node:readline';
import {chromium, devices, webkit} from 'playwright';

const fixture=spawn('python',['-B','tests/issue63_browser_server.py'],{stdio:['ignore','pipe','inherit']});
const lines=createInterface({input:fixture.stdout});
const url=await new Promise((resolve,reject)=>{
  lines.on('line',line=>{if(line.startsWith('FIXTURE '))resolve(line.slice(8));});
  fixture.once('error',reject);
  fixture.once('exit',code=>reject(new Error('Fixture exited '+code)));
});
const oldUrl=new URL('/activate-driver/browser-fixture-old-qr',url).href;
mkdirSync('browser-artifacts',{recursive:true});

async function verifyProfile(browser, profile, options){
  const context=await browser.newContext(options);
  try{
    await context.addInitScript(()=>{localStorage.clear();sessionStorage.clear()});
    const page=await context.newPage();
    // QR stylesheets, form and all driver requests are served by the real local app.
    for(let retry=0;retry<10;retry++){
      try{await page.goto(oldUrl);break}catch(error){
        if(retry===9)throw error;
        await new Promise(resolve=>setTimeout(resolve,150));
      }
    }
    assert.equal(page.url(),url);
    const pin=page.getByLabel('司機 PIN');
    await pin.waitFor();
    assert.equal(await pin.getAttribute('type'),'password');
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    await page.screenshot({path:`browser-artifacts/issue63-${profile}-pin.png`});
    if(profile==='desktop-chrome'){
      await pin.fill('9999');
      await page.getByRole('button',{name:'登入今日配送'}).click();
      await page.getByText('無法登入',{exact:false}).waitFor();
      await page.screenshot({path:'browser-artifacts/issue63-desktop-pin-error.png'});
    }
    await pin.fill('0421');
    await page.getByRole('button',{name:'登入今日配送'}).click();
    await page.getByRole('heading',{name:'今日配送',exact:true}).waitFor();
    await page.goto(url); // A shortcut/reopen with Web Storage wiped can resume the cookie.
    await page.getByRole('heading',{name:'今日配送',exact:true}).waitFor();
    await page.screenshot({path:`browser-artifacts/issue63-${profile}-signed-in.png`});
    const cookie=(await context.cookies()).find(item=>item.name==='driver_session');
    assert.equal(cookie?.httpOnly,true);
    assert.equal(cookie?.sameSite,'Strict');
    assert.equal(await page.evaluate(()=>sessionStorage.getItem('driver_session_token')),null);
    await context.clearCookies();
    await page.goto(url);
    await pin.waitFor();
    await pin.fill('0421');
    await page.getByRole('button',{name:'登入今日配送'}).click();
    await page.getByRole('button',{name:'登出',exact:true}).click();
    await pin.waitFor();
    await page.reload();
    await pin.waitFor();
    console.log(profile+' PASS');
  }finally{await context.close()}
}

try{
  const chrome=await chromium.launch();
  try{
    await verifyProfile(chrome,'desktop-chrome',devices['Desktop Chrome']);
    await verifyProfile(chrome,'android-chrome',devices['Pixel 7']);
    await verifyProfile(chrome,'android-samsung', {...devices['Galaxy S9+'],
      userAgent:devices['Galaxy S9+'].userAgent+' SamsungBrowser/25.0'});
    await verifyProfile(chrome,'desktop-edge', {...devices['Desktop Chrome'],
      userAgent:devices['Desktop Chrome'].userAgent+' Edg/141.0.0.0'});
  }finally{await chrome.close()}
  const safari=await webkit.launch();
  try{await verifyProfile(safari,'iphone-webkit',devices['iPhone 13'])}
  finally{await safari.close()}
}finally{
  lines.close();
  fixture.kill();
}
