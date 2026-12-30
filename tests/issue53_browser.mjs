import assert from 'node:assert/strict';
import {mkdirSync, readFileSync} from 'node:fs';
import {chromium, devices} from 'playwright';

const assets = new URL('../app/static/', import.meta.url);
const source = name => readFileSync(new URL(name, assets), 'utf8');
const quantities = {document: 15, document_return: 0, outbound: 33, inbound: 44};
const itemCards = {
  document: ['document','公文','rgb(121, 82, 163)','此處不要填圖書箱數','沒有公文，填0','received'],
  outbound: ['book-box','圖書箱','rgb(22, 115, 74)','只填箱數，不是公文數量或書本冊數','沒有圖書箱，填0','received'],
  document_return: ['document','公文','rgb(121, 82, 163)','此處不要填圖書箱數','沒有公文，填0','sent'],
  inbound: ['book-box','圖書箱','rgb(22, 115, 74)','只填箱數，不是公文數量或書本冊數','沒有圖書箱，填0','sent']
};

async function assertItemCards(root, editableKeys=[], comparison=false, compact=false) {
  assert.equal(await root.locator('.quantity-card').count(),4);
  for (const [key,[kind,title,color,prompt,zero,direction]] of Object.entries(itemCards)) {
    const card=root.locator(`[data-quantity-key="${key}"]`);
    assert.equal(await card.count(),1);
    assert.equal(await card.getAttribute('data-item-kind'),kind);
    const heading=card.locator('.quantity-item-heading');
    assert.equal(await heading.locator('strong').textContent(),title);
    assert.equal(await heading.evaluate(el=>getComputedStyle(el).color),color);
    assert.equal(await heading.locator(`svg[data-item-icon="${kind}"]`).isVisible(),true);
    if (!comparison) {
      assert.equal(await card.evaluate(el=>el.closest('[data-direction]').dataset.direction),direction);
    }
    if (editableKeys.includes(key)) {
      assert.equal(await card.getByRole('spinbutton').getAttribute('name'),key);
      if(compact||(kind==='book-box'&&await root.evaluate(el=>Boolean(el.closest('#work')&&document.getElementById('branchSignDock')))))assert.equal(await card.getByText(prompt,{exact:false}).count(),0);
      else await card.getByText(prompt,{exact:false}).waitFor();
      assert.equal((await card.locator('.quantity-zero').textContent()).trim(),zero);
    } else {
      assert.equal(await card.locator('.quantity-zero').count(),0);
    }
  }
}

mkdirSync('browser-artifacts',{recursive:true});
const browser = await chromium.launch(process.env.MM_BROWSER_EXECUTABLE?{executablePath:process.env.MM_BROWSER_EXECUTABLE}:{});
try {
  for (const profile of ['Desktop Chrome', 'iPhone 13']) {
    const page = await browser.newPage(devices[profile]);
    const failures = [];
    page.on('pageerror', error => failures.push(error.message));
    page.on('dialog', async dialog => {
      await dialog.accept();
    });
    const delivery = {
      id: 1, row_version: 2, service_date: '2026-12-07', branch_name: '匿名分館', route_code: '4',
      quantity_sources: {document: '總館預填', outbound: '司機填寫', inbound: '司機先行記錄'},
      quantity_history: {document: {min: 0, max: 5}, inbound: {min: 0, max: 7}},
      status: 'WAITING_DRIVER', can_sign:true, requires_actual_receipt:true, today:'2026-12-07', document_final: 15, document_return_final: null,
      outbound_final: 33, inbound_final: 44
    };
    const submissions = [];
    const driverConfirmations = [];
    const officeSubmissions = [];
    const driverEdits = [];
    let driverEditing=false, versionConflictOnce=false, loseSignResponseOnce=false, failSaveOnce=false;
    await page.addInitScript(() => sessionStorage.setItem('driver_session_token', 'fixture'));
    const driverStop = {...delivery, route_code: '1', status: 'WAITING_DRIVER_RECONFIRM',
      document_return_final: 0, document_correction: {id: 41, reason: '匿名盤點更正', signer: '測試簽收人',
        document: 16, document_return: 1, outbound: 34, inbound: 45}};
    const prefix = '/api/branch-session/';
    await page.route('**/*', async route => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/branch') {
        return route.fulfill({contentType: 'text/html',
          body: source('branch.html').replace('data-branch-token="__BRANCH_TOKEN__"', 'data-branch-token="fixture"')});
      }
      if (path === '/office-fixture') {
        return route.fulfill({contentType:'text/html',body:`<!doctype html><meta charset="utf-8">
          <meta name="viewport" content="width=device-width, initial-scale=1">
          <link rel="stylesheet" href="/static/style.css">
          <link rel="stylesheet" href="/static/delivery-quantities.css">
          <dialog id="officeDriverInfoDialog"></dialog>
          <script src="/static/route-identity.js"></script><script src="/static/delivery-quantities.js"></script>
          <script src="/static/office-driver-info.js"></script>
          <script>
            const api=async (path,options)=> (await fetch(path,options)).json();
            const statusText=value=>value;
            openOfficeDriverInfo();
          </script>`});
      }
      if (path.startsWith('/api/office-driver-info')) {
        if (route.request().method()==='POST') {
          officeSubmissions.push(route.request().postDataJSON());
          return route.fulfill({json:{ok:true}});
        }
        return route.fulfill({json:{service_date:'2026-12-07',today:'2026-12-08',stops:[{
          id:2,route_code:'4',branch_code:'fixture',branch_name:'匿名分館',owner_name:'測試司機',
          status:'WAITING_DRIVER',row_version:3,eligible:true,
          quantities:{document:5,document_return:null,outbound:33,inbound:null},
          quantity_sources:{document:'總館預填',outbound:'司機填寫'},
          draft:{quantities:{document:5,outbound:33},reason:'歷史代填測試'}
        }]}});
      }
      if (path === '/driver') {
        return route.fulfill({contentType: 'text/html', body: source('driver.html')});
      }
      if (path.startsWith('/api/driver/')) {
        const endpoint = path.slice('/api/driver/'.length);
        if (endpoint === 'deliveries/1/confirm') {
          driverConfirmations.push(route.request().postDataJSON());
          return route.fulfill({json: {ok: true}});
        }
        if(endpoint==='deliveries/1/outbound'||endpoint==='deliveries/1/inbound'){
          driverEdits.push({endpoint,...route.request().postDataJSON()});
          return route.fulfill({json:{ok:true}});
        }
        const rows = endpoint === 'today'
          ? driverEditing?[{...driverStop,status:'WAITING_DRIVER',outbound_final:null}]:
            !driverConfirmations.length?[driverStop]:[{...driverStop,status:'STOP_COMPLETED',outbound_final:34,inbound_final:45,document_final:16,document_return_final:1,document_correction:null,corrected_at:'2026-12-08T12:00:00'}]
          : [];
        return route.fulfill({json: endpoint === 'tomorrow-prefill' ? {service_date: '2026-12-05', rows} : rows});
      }
      if (path.startsWith('/static/') && /\.(css|js)$/.test(path)) {
        return route.fulfill({path: new URL(path.slice(8), assets).pathname});
      }
      if (!path.startsWith(prefix)) return route.abort();
      const endpoint = path.slice(prefix.length);
      const responses = {
        verify: {session: 'fixture'}, today: delivery, history: {records: [delivery], total: 1},
        tasks: {historical: [], selected: delivery}, signers: [{id: 1, name: '測試簽收人', active: 1}],
        'select-task': {ok: true}, 'school-tasks': {tasks:[],routes:[{id:1,code:'4',name:'示範路線'},{id:2,code:'3',name:'跨線支援'}],default_route_id:1,locked:false}
      };
      if (endpoint === 'sign' || endpoint === 'correct-document') {
        if(failSaveOnce){failSaveOnce=false;return route.fulfill({status:503,json:{detail:'測試暫時無法儲存'}})}
        submissions.push(route.request().postDataJSON());
        const submitted=submissions.at(-1);
        if(endpoint==='sign'&&versionConflictOnce){
          versionConflictOnce=false;delivery.row_version++;
          return route.fulfill({status:409,json:{detail:'配送資料已更新，請重新核對'}});
        }
        Object.assign(delivery, {status: 'STOP_COMPLETED', branch_signed_at: '2026-12-02T10:00',can_sign:false,
          branch_signature:submitted.signature,signer_name:submitted.signer,receipt_at:submitted.receipt_at,
          initial_receipt_quantities:submitted.quantity_review,signed_quantities:submitted.quantity_review,
          can_correct_document: endpoint === 'sign', document_return_final: 0});
        if(endpoint==='sign'&&loseSignResponseOnce){
          loseSignResponseOnce=false;
          return route.abort('failed');
        }
        return route.fulfill({json: {ok: true}});
      }
      assert.ok(endpoint in responses, endpoint);
      return route.fulfill({json: responses[endpoint]});
    });
    await page.goto('https://fixture.invalid/branch');
    await page.locator('#pin').fill('1234');
    await page.locator('#verify button').click();
    await page.getByText('不必等待司機開啟系統。',{exact:false}).waitFor();
    await page.locator('#actualReceived').waitFor();
    await page.locator('#branchSignDockButton').waitFor();
    await page.locator('#branchHistory > summary').waitFor();
    assert.equal(await page.locator('#branchHistory').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#branchSigners').evaluate(el=>el.open),false);
    assert.equal(await page.locator('#branchSignDock').evaluate(el=>getComputedStyle(el).position),'fixed');
    await page.locator('#branchSignDockButton').click();
    assert.equal(await page.locator('#sig').isVisible(),false);
    assert.equal(await page.locator('#out').getAttribute('readonly'),null);
    assert.equal(await page.locator('#branchSignBtn').isVisible(),false);
    assert.equal(await page.getByText('分館簽名已送出').count(), 0);
    assert.equal(submissions.length, 0);
    delivery.status = 'WAITING_BRANCH';
    delivery.requires_actual_receipt=false;
    delivery.row_version++;
    await page.evaluate(()=>load());
    await page.locator('#out[readonly]').waitFor();
    await assertItemCards(page.locator('#work .delivery-quantities'),['document','document_return','inbound']);
    const geometry=await page.locator('#work .delivery-quantities .quantity-card').evaluateAll(rows=>rows.map(row=>row.getBoundingClientRect().top));
    if(profile==='iPhone 13')assert.equal(new Set(geometry).size,4);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    assert.equal(await page.locator('#sig').isVisible(),false);
    delivery.status = 'LATE_BRANCH_PENDING';
    delivery.today='2026-12-08';
    delivery.row_version++;
    await page.evaluate(()=>load());
    await page.getByText('來源：總館預填，請核對。', {exact:false}).waitFor();
    await assertItemCards(page.locator('#work .delivery-quantities'),Object.keys(itemCards));
    assert.equal(await page.locator('#sig').isVisible(),false);
    assert.equal(await page.locator('#docReturn').inputValue(),'');
    assert.equal(await page.locator('[data-quantity-check]').count(),0);
    assert.equal(await page.locator('#branchSignDockButton').textContent(),'前往填寫數量');
    await page.locator('#branchSignDockButton').click();
    assert.equal(await page.locator('#quantityMissingNotice').isVisible(),true);
    assert.equal(await page.locator('#sig').isVisible(),false);
    await page.locator('[data-zero-for="docReturn"]').click();
    assert.equal(await page.locator('#docReturn').inputValue(),'0');
    assert.equal(await page.locator('#inn').inputValue(),'44');
    await page.locator('[data-zero-for="inn"]').click();
    assert.equal(await page.locator('#inn').inputValue(),'0');
    assert.equal(await page.locator('#docReturn').inputValue(),'0');
    await page.locator('#inn').fill('44');
    await page.locator('#inn').fill('');
    await page.locator('#receiptAt').focus();
    assert.equal(await page.locator('#inn').inputValue(),'44','saved value is restored on blur');
    assert.match(await page.locator('#inn-origin').textContent(),/沿用原紀錄/);
    assert.equal(await page.locator('#receiptAt').inputValue(),'','historical receipt does not auto-fill today');
    assert.equal(await page.locator('#branchSignDockButton').textContent(),'前往填寫實際簽收時間');
    await page.locator('#branchSignDockButton').click();
    assert.equal(await page.locator('#sig').isVisible(),false);
    await page.locator('#receiptAt').fill('2026-12-06T10:30');
    assert.equal(await page.locator('#branchSignDockButton').textContent(),'前往填寫實際簽收時間');
    await page.locator('#receiptAt').fill('2026-12-07T10:30');
    async function review() {
      if(await page.locator('#sig').isVisible())return;
      assert.equal(await page.locator('#branchSignDockButton').textContent(),'確認四項數量，前往簽名');
      await page.locator('#branchSignDockButton').click();
      await page.locator('#sig').waitFor();
    }
    const size=profile==='iPhone 13'?'mobile':'desktop';
    const guide=async (state,selector)=>{
      await page.locator(selector).evaluate(el=>el.scrollIntoView({block:'start',behavior:'instant'}));
      await page.screenshot({path:`browser-artifacts/PR83-${size}-${state}.png`});
    };
    const screenshot=state=>page.locator('#work').screenshot({path:`browser-artifacts/issue61-${size}-${state}.png`});
    await screenshot('quantities');
    await guide('01-pickup','#work');
    await guide('02-history-time','#receiptAt');
    await review();
    await page.locator('#quantityReview').waitFor();
    assert.equal(await page.locator('#sig').isVisible(),true);
    assert.equal(await page.locator('#confirmQuantityReview').count(),0);
    assert.equal(await page.locator('[data-quantity-check]').count(),0);
    await assertItemCards(page.locator('#quantityReview'),[],true);
    assert.equal(await page.locator('[data-review="document_return"]').textContent(),'0');
    assert.equal(await page.locator('[data-review="inbound"]').textContent(),'44 箱');
    await page.getByText('與平常數量不同，請核對：',{exact:false}).waitFor();
    await screenshot('review');
    await guide('03-select-signer','#branchSigningStep');
    // Changing any quantity invalidates the one confirmation and hides signing.
    await page.locator('#doc').fill('16');
    assert.equal(await page.locator('#sig').isVisible(),false);
    assert.equal(await page.locator('#quantityReview').isVisible(),false);
    await page.locator('#doc').fill('15');
    async function sign() {
      await review();
      if(await page.locator('#signer').inputValue()===''){
        assert.equal(await page.locator('#sig').getAttribute('aria-disabled'),'true');
        assert.match(await page.locator('#branchSignatureNotice').textContent(),/先選擇簽收人員/);
      }
      await page.locator('#signer').selectOption('1');
      assert.equal(await page.locator('#sig').getAttribute('aria-disabled'),'false');
      const canvas = page.locator('#sig');
      await canvas.scrollIntoViewIfNeeded();
      const button=page.locator('#branchSignBtn, #branchCorrectBtn');
      assert.equal(await button.isDisabled(),true);
      // A visible dot must not count as a completed signature.
      await canvas.evaluate(el=>{
        el.getContext('2d').fillRect(100,100,3,3);
        el.dispatchEvent(new PointerEvent('pointerup'));
      });
      assert.equal(await button.isDisabled(),true);
      assert.match(await page.locator('#branchSignatureNotice').textContent(),/簽名筆跡過少/);
      await page.getByRole('button',{name:'清除簽名'}).click();
      assert.equal(await button.isDisabled(),true);
      const box = await canvas.boundingBox();
      assert.equal(await canvas.evaluate(el=>{const r=el.getBoundingClientRect();return document.elementFromPoint(r.left+12,r.top+12)===el&&document.elementFromPoint(r.left+60,r.top+34)===el}),true,'signature must stay in view after clearing');
      await page.mouse.move(box.x + 12, box.y + 12);
      await page.mouse.down();
      await page.mouse.move(box.x + 60, box.y + 34, {steps: 5});
      await page.mouse.up();
      assert.equal(await button.isDisabled(),false);
    }
    await sign();
    const savedInk=await page.locator('#sig').evaluate(el=>el.toDataURL());
    await guide('04-submit','#sig');
    failSaveOnce=true;
    await page.locator('#branchSignDockButton').click();
    await page.waitForFunction(()=>document.getElementById('branchSignDockStatus').textContent.includes('測試暫時無法儲存'));
    assert.equal(await page.locator('#sig').evaluate(el=>el.toDataURL()),savedInk);
    assert.equal(submissions.length,0);
    await guide('05-retry','#sig');
    await page.locator('#branchSignDockButton').click();
    await page.locator('#branchSignDock').waitFor({state:'hidden'});
    await page.locator('.branch-receipt-success').waitFor();
    await guide('06-success','.branch-receipt-success');
    assert.equal(await page.locator('#branchHistory').evaluate(el=>el.open),false);
    await page.locator('#branchHistory > summary').click();
    const edit = page.locator('.history-desktop:visible button, .history-mobile:visible button')
      .filter({hasText: '更正公文／圖書箱數'});
    await edit.click();
    assert.equal(await page.locator('.branch-swap-tools').evaluate(el=>el.open),false);
    await page.locator('.branch-swap-tools summary').click();
    assert.equal(await page.getByRole('button',{name:'互換收到的公文／圖書箱數'}).isVisible(),true);
    await page.locator('.branch-swap-tools summary').click();
    assert.equal(submissions[0].document_return, 0);
    assert.equal('inbound' in submissions[0], false);
    assert.deepEqual(submissions[0].quantity_review, quantities);
    for (const [key, value] of Object.entries(quantities)) {
      await page.locator('#corrected-' + key).fill(String(value + 1));
    }
    await assertItemCards(page.locator('#work .delivery-quantities'),Object.keys(itemCards));
    // The single confirmation reveals the precise missing reason, rather than silently disabling send.
    await review();
    assert.equal(await page.locator('#branchCorrectBtn').isDisabled(),true);
    assert.match(await page.locator('#branchSubmitNotice').textContent(),/先勾選更正原因/);
    assert.equal(await page.locator('#branchSignDockButton').textContent(),'前往選擇更正原因');
    await page.getByLabel('實際清點數量與原紀錄不符',{exact:true}).check();
    await page.getByLabel('其他',{exact:true}).check();
    assert.equal(await page.locator('#reason').inputValue(),'');
    assert.match(await page.locator('#branchSubmitNotice').textContent(),/填寫「其他」更正原因/);
    await page.locator('#reason-other').fill('匿名盤點更正');
    assert.equal(await page.locator('#reason').inputValue(),'實際清點數量與原紀錄不符；其他：匿名盤點更正');
    await screenshot('correction');
    await guide('07-correction','#reason-picker');
    await sign();
    await page.locator('#branchSignDockButton').click();
    await page.locator('#branchCorrectBtn').waitFor({state: 'detached'});
    for (const [key, value] of Object.entries(quantities)) {
      assert.equal(submissions[1][key], value + 1);
    }
    assert.deepEqual(submissions[1].quantity_review,
      Object.fromEntries(Object.entries(quantities).map(([key,value])=>[key,value+1])));
    assert.match(submissions[1].signature, /^data:image\/png;base64,/);
    await page.goto('https://fixture.invalid/driver');
    const confirmCorrection = page.getByRole('button', {name: '確認更正・完成本站'});
    await confirmCorrection.waitFor();
    await assertItemCards(page.locator('#list .delivery-quantities'));
    await page.locator('#list .delivery-quantities').screenshot({path:`browser-artifacts/issue61-${size}-driver-review.png`});
    for (const [before, after] of [[15, 16], [0, 1], [33, 34], [44, 45]]) {
      const unit=before>=33?' 箱':'';
      await page.getByText(before + unit + ' → ' + after + unit, {exact: true}).waitFor();
    }
    await confirmCorrection.click();
    await confirmCorrection.waitFor({state: 'detached'});
    assert.deepEqual(driverConfirmations, [{document_correction_id:41,row_version:2,quantity_review:{document:16,document_return:1,outbound:34,inbound:45}}]);
    const completedStop = page.locator('details[data-completed-stop="1"]');
    await completedStop.locator('summary').waitFor();
    // The completed stop is still accessible and only the latest confirmed counts appear.
    if(!await completedStop.evaluate(el=>el.open))await completedStop.locator('summary').click();
    await completedStop.getByText('34 箱',{exact:true}).waitFor();
    await completedStop.getByText('45 箱',{exact:true}).waitFor();
    assert.equal(await completedStop.getByText('33 箱 → 34 箱',{exact:true}).count(),0);
    assert.equal(await completedStop.locator('input').count(),0);
    driverEditing=true;
    await page.goto('https://fixture.invalid/driver');
    await page.locator('#o1').waitFor();
    await assertItemCards(page.locator('#list .delivery-quantities'),['outbound'],false,true);
    await page.locator('[data-zero-for="o1"]').click();
    await Promise.all([
      page.waitForResponse(response=>response.url().endsWith('/api/driver/today')),
      page.getByRole('button',{name:'儲存送出數量'}).click()
    ]);
    assert.deepEqual(driverEdits,[{endpoint:'deliveries/1/outbound',qty:0,row_version:2}]);
    await page.goto('https://fixture.invalid/office-fixture');
    await page.getByText('來源：管理者暫存，請核對。',{exact:false}).first().waitFor();
    await assertItemCards(page.locator('#officeDriverFields .delivery-quantities'),Object.keys(itemCards));
    await page.locator('[data-zero-for="office-qty-inbound"]').click();
    await page.getByRole('button',{name:'送出並開放歷史補簽'}).click();
    await page.getByText('已開放分館簽收，後續由責任司機確認。').waitFor();
    assert.equal(officeSubmissions[0].inbound,0);
    assert.equal('document_return' in officeSubmissions[0],false);
    // Today's signing keeps the warehouse field readonly and submits all four values
    // under their original keys. Distinct values make a direction or item swap visible.
    const todayQuantities={document:2,document_return:7,outbound:23,inbound:31};
    Object.assign(delivery,{
      status:'WAITING_BRANCH',can_sign:true,requires_actual_receipt:false,today:'2026-12-08',service_date:'2026-12-08',row_version:12,
      document_final:2,document_return_final:null,outbound_final:23,inbound_final:null,
      branch_signed_at:null,can_correct_document:false
    });
    await page.goto('https://fixture.invalid/branch');
    await page.locator('#pin').fill('1234');
    await page.locator('#verify button').click();
    await page.locator('#out[readonly]').waitFor();
    await page.locator('#docReturn').fill('7');
    await page.locator('#inn').fill('31');
    await review();
    await assertItemCards(page.locator('#quantityReview'),[],true);
    for(const [key,value] of Object.entries(todayQuantities)){
      const unit=itemCards[key][0]==='book-box'?' 箱':'';
      assert.equal(await page.locator(`[data-review="${key}"]`).textContent(),value+unit);
    }
    await screenshot('today-review');
    await sign();
    await page.locator('#branchSignDockButton').click();
    await page.getByText('分館簽名已送出',{exact:true}).waitFor();
    assert.deepEqual(submissions[2].quantity_review,todayQuantities);
    for(const [key,value] of Object.entries(todayQuantities))assert.equal(submissions[2][key],value);
    assert.equal(submissions[2].row_version,12);
    await page.getByText('簽收成功，已重新讀取並核對四項數量及簽名。',{exact:true}).waitFor();
    await page.locator('#branchSchool > summary').click();
    await page.locator('#branchSchool input[name="school"]').fill('示範國小');
    await page.locator('#branchSchool input[name="receive"]').fill('5');
    await page.locator('#branchSchool input[name="send"]').fill('8');
    await page.locator('#branchSchool select[name="rr"]').selectOption('2');
    await guide('08-school','#branchSchool');
    // Branch signs independently, encounters a stale-version conflict once,
    // then the server saves the re-reviewed receipt but its response is lost.
    // Inputs must survive; a successful readback must not issue another POST.
    Object.assign(delivery,{
      status:'WAITING_DRIVER',can_sign:true,requires_actual_receipt:true,today:'2026-12-08',service_date:'2026-12-08',row_version:20,
      document_final:null,document_return_final:null,outbound_final:null,inbound_final:null,
      branch_signed_at:null,branch_signature:null,receipt_at:null,can_correct_document:false
    });
    await page.goto('https://fixture.invalid/branch');
    await page.locator('#pin').fill('1234');
    await page.locator('#verify button').click();
    await page.locator('#actualReceived').check();
    const independentCounts={document:0,document_return:4,outbound:17,inbound:9};
    for(const [id,value] of Object.entries({doc:0,docReturn:4,out:17,inn:9}))await page.locator('#'+id).fill(String(value));
    await page.locator('#receiptAt').fill('2026-12-08T10:30');
    await page.locator('#note').fill('資料更新後仍須保留');
    await sign();
    versionConflictOnce=true;
    await page.locator('#branchSignDockButton').click();
    await page.getByText('配送資料已更新，已保留您輸入的內容。請核對最新數量後重新簽名。',{exact:true}).waitFor();
    for(const [id,value] of Object.entries({doc:0,docReturn:4,out:17,inn:9}))assert.equal(await page.locator('#'+id).inputValue(),String(value));
    assert.equal(await page.locator('#note').inputValue(),'資料更新後仍須保留');
    assert.equal(await page.locator('#actualReceived').isChecked(),true);
    assert.equal(await page.locator('#sig').isVisible(),false);
    await sign();
    loseSignResponseOnce=true;
    await page.locator('#branchSignDockButton').click();
    await page.getByText('簽收成功，已重新讀取並核對四項數量及簽名。',{exact:true}).waitFor();
    assert.equal(submissions.length,5);
    assert.equal(submissions[3].row_version,20);
    assert.equal(submissions[4].row_version,21);
    assert.deepEqual(submissions[4].quantity_review,independentCounts);
    assert.equal(submissions[4].actual_received,true);
    // Re-sign an unchanged delivery without editing any quantity input.
    Object.assign(delivery,{status:'STOP_COMPLETED',can_sign:false,can_correct_document:true,
      document_final:0,document_return_final:4,outbound_final:17,inbound_final:9,row_version:22});
    await page.evaluate(()=>load());
    await page.locator('#work .branch-correct-action').click();
    for(const [key,value] of Object.entries(independentCounts)){
      assert.equal(await page.locator('#corrected-'+key).inputValue(),String(value));
    }
    await page.getByLabel('數量無誤，重新簽名',{exact:true}).check();
    await sign();
    await page.locator('#branchSignDockButton').click();
    await page.locator('#branchCorrectBtn').waitFor({state:'detached'});
    assert.equal(submissions.length,6);
    assert.deepEqual(submissions[5].quantity_review,independentCounts);
    for(const [key,value] of Object.entries(independentCounts))assert.equal(submissions[5][key],value);
    assert.equal(submissions[5].reason,'數量無誤，重新簽名');
    assert.deepEqual(failures, []);
    console.log(profile + ' PASS');
    await page.close();
  }
} finally {
  await browser.close();
}
