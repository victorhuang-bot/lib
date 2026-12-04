import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {chromium, devices} from 'playwright';

const assets = new URL('../app/static/', import.meta.url);
const source = name => readFileSync(new URL(name, assets), 'utf8');
const quantities = {document: 15, document_return: 0, outbound: 33, inbound: 44};
const browser = await chromium.launch();
try {
  for (const profile of ['Desktop Chrome', 'iPhone 13']) {
    const page = await browser.newPage(devices[profile]);
    const failures = [];
    page.on('pageerror', error => failures.push(error.message));
    let confirmationText;
    page.on('dialog', async dialog => {
      confirmationText = dialog.message();
      await dialog.accept();
    });
    const delivery = {
      id: 1, row_version: 2, service_date: '2026-12-01', branch_name: '匿名分館',
      status: 'WAITING_DRIVER', document_final: 15, document_return_final: null,
      outbound_final: 33, inbound_final: 44
    };
    const submissions = [];
    const driverConfirmations = [];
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
      if (path === '/driver') {
        return route.fulfill({contentType: 'text/html', body: source('driver.html')});
      }
      if (path.startsWith('/api/driver/')) {
        const endpoint = path.slice('/api/driver/'.length);
        if (endpoint === 'deliveries/1/confirm') {
          driverConfirmations.push(route.request().postDataJSON());
          return route.fulfill({json: {ok: true}});
        }
        const rows = endpoint === 'today' && !driverConfirmations.length ? [driverStop] : [];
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
        'select-task': {ok: true}
      };
      if (endpoint === 'sign' || endpoint === 'correct-document') {
        submissions.push(route.request().postDataJSON());
        Object.assign(delivery, {status: 'STOP_COMPLETED', branch_signed_at: '2026-12-02T10:00',
          can_correct_document: endpoint === 'sign', document_return_final: 0});
        return route.fulfill({json: {ok: true}});
      }
      assert.ok(endpoint in responses, endpoint);
      return route.fulfill({json: responses[endpoint]});
    });
    await page.goto('https://fixture.invalid/branch');
    await page.locator('#pin').fill('1234');
    await page.locator('#verify button').click();
    await page.getByText('已通過分館驗證，等待司機開放本站簽收。').waitFor();
    assert.equal(await page.locator('#branchSignBtn').count(), 0);
    assert.equal(await page.getByText('分館簽名已送出').count(), 0);
    assert.equal(submissions.length, 0);
    delivery.status = 'LATE_BRANCH_PENDING';
    delivery.row_version++;
    await page.getByRole('button', {name:'更新配送狀態'}).click();
    await page.locator('#docReturn').fill('0');
    await page.locator('#inn').fill('');
    await page.locator('#inn').fill('44');
    await page.locator('#inn').fill('');
    async function sign() {
      await page.locator('#signer').selectOption('1');
      const canvas = page.locator('#sig');
      await canvas.scrollIntoViewIfNeeded();
      const box = await canvas.boundingBox();
      await page.mouse.move(box.x + 12, box.y + 12);
      await page.mouse.down();
      await page.mouse.move(box.x + 60, box.y + 34, {steps: 5});
      await page.mouse.up();
    }
    await sign();
    await page.locator('#branchSignBtn').click();
    assert.match(confirmationText, /公文－分館送出：0/);
    assert.match(confirmationText, /圖書－分館送出：44/);
    const edit = page.locator('.history-desktop:visible button, .history-mobile:visible button')
      .filter({hasText: '更正配送數量'});
    await edit.click();
    assert.equal(submissions[0].document_return, 0);
    assert.equal('inbound' in submissions[0], false);
    for (const [key, value] of Object.entries(quantities)) {
      await page.locator('#corrected-' + key).fill(String(value + 1));
    }
    await page.locator('#reason').fill('匿名盤點更正');
    await sign();
    await page.locator('#branchCorrectBtn').click();
    await page.locator('#branchCorrectBtn').waitFor({state: 'detached'});
    for (const [key, value] of Object.entries(quantities)) {
      assert.equal(submissions[1][key], value + 1);
    }
    assert.match(submissions[1].signature, /^data:image\/png;base64,/);
    await page.goto('https://fixture.invalid/driver');
    const confirmCorrection = page.getByRole('button', {name: '確認更正・完成本站'});
    await confirmCorrection.waitFor();
    for (const [before, after] of [[15, 16], [0, 1], [33, 34], [44, 45]]) {
      await page.getByText(before + ' → ' + after, {exact: true}).waitFor();
    }
    await confirmCorrection.click();
    await confirmCorrection.waitFor({state: 'detached'});
    assert.deepEqual(driverConfirmations, [{document_correction_id: 41}]);
    assert.deepEqual(failures, []);
    console.log(profile + ' PASS');
    await page.close();
  }
} finally {
  await browser.close();
}
