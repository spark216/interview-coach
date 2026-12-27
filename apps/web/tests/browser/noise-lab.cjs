const assert = require('node:assert/strict');
const { resolve } = require('node:path');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench } = require('./workbench.cjs');

async function main() {
  const runtime = createRuntime('noise-lab');
  const origin = 'http://127.0.0.1:15192';
  const live = Boolean(process.env.LINGXI_NOISE_TEST_ROOT);
  process.env.RETEST_NOISE_LAB_DIR = process.env.LINGXI_NOISE_TEST_ROOT || '';
  const server = startWorkbench(runtime, 15192, 18792);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({ channel: 'msedge' });
    const page = await browser.newPage({ viewport: { width: 1366, height: 960 }, reducedMotion: 'reduce' });
    page.setDefaultTimeout(15000);
    const errors = [];
    const submissions = [];
    page.on('pageerror', e => errors.push(e.name));
    page.on('request', request => {
      if (request.method() === 'POST') submissions.push([new URL(request.url()).pathname, request.postData()]);
    });
    const button = name => page.getByRole('button', { name, exact: true });
    const bars = page.locator('.bench-bar strong');
    async function visitFromScrolledPage(width) {
      await page.setViewportSize({ width, height: 616 });
      await page.goto(origin + '/topics');
      await page.locator('.topic-row').first().waitFor();
      await page.evaluate(() => window.scrollTo({ top: document.body.scrollHeight, behavior: 'instant' }));
      assert.ok(await page.evaluate(() => window.scrollY > 0));
      if (width < 900) await button('语音工具').click();
      const nav = width < 900 ? page.getByRole('dialog', { name: '语音工具' }) : page.locator('.sidebar');
      await nav.getByRole('link', { name: '语音评测' }).click();
      await button('原始').waitFor();
      assert.equal(await page.evaluate(() => window.scrollY), 0, 'The next page must open at the top');
      await page.evaluate(() => window.scrollTo({ top: 180, behavior: 'instant' }));
      const offset = await page.evaluate(() => window.scrollY);
      assert.ok(offset > 0);
      await page.getByRole('link', { name: '噪声检测实验' }).evaluate(el => el.click());
      await page.getByRole('heading', { name: '突发噪声 · 144 个窗口' }).waitFor();
      assert.equal(await page.evaluate(() => window.scrollY), 0);
      await page.goBack();
      await button('原始').waitFor();
      await page.waitForFunction(y => window.scrollY === y, offset);
      await page.getByRole('link', { name: '噪声检测实验' }).click();
      await page.getByRole('heading', { name: '突发噪声 · 144 个窗口' }).waitFor();
    }
    await visitFromScrolledPage(390);
    await visitFromScrolledPage(1280);
    assert.deepEqual(await bars.allTextContents(), ['50.00%', '59.03%', '97.22%']);
    await button('高噪声检出率').click();
    assert.deepEqual(await bars.allTextContents(), ['0.00%', '18.06%', '94.44%']);
    await button('扫频声').click();
    assert.deepEqual(await bars.allTextContents(), ['100.00%', '0.00%', '0.00%']);
    await button('未加噪声').click();
    assert.deepEqual(await bars.allTextContents(), ['—', '—', '—']);
    await button('总正确率').click();
    assert.deepEqual(await bars.allTextContents(), ['100.00%', '100.00%', '100.00%']);
    await button('常规混合').click();
    assert.deepEqual(await bars.allTextContents(), ['87.67%', '99.83%', '99.83%']);
    await button('模拟敲击').click();
    assert.deepEqual(await bars.allTextContents(), ['50.00%', '50.00%', '75.00%']);
    await button('突发噪声').click();
    assert.deepEqual(submissions, []);
    if (live) {
      const finished = page.waitForResponse(r => r.url() === origin + '/api/benchmarks/noise/run');
      await button('本机复测').click();
      const response = await finished;
      assert.equal(response.status(), 200);
      const report = await response.json();
      assert.equal(report.precision, 'int8');
      assert.equal(report.groups.bursts.original.windows, 144);
      await page.getByText(/本机实测 · 全部条件用时/).waitFor();
      assert.deepEqual(submissions, [['/api/benchmarks/noise/run', null]]);
      const before = await bars.allTextContents();
      const rows = report.groups.bursts;
      const expected = ['energy', 'original', 'transients'].map(key =>
        (100 * (144 - rows[key].miss - rows[key].false_alarm) / 144).toFixed(2) + '%');
      assert.deepEqual(before, expected);
      rows.original.high_noise = 3;
      report.extra = 'do-not-display';
      await page.route('**/api/benchmarks/noise/run', route => route.fulfill({ json: report }));
      await button('本机复测').click();
      await page.getByRole('alert').waitFor();
      assert.deepEqual(await bars.allTextContents(), before);
      assert.doesNotMatch(await page.locator('body').innerText(), /do-not-display/);
      await page.reload();
      await button('本机复测').waitFor();
      assert.deepEqual(await bars.allTextContents(), ['50.00%', '59.03%', '97.22%']);
    } else {
      await page.getByText(/当前没有启用本机实验/).waitFor();
      assert.equal(await button('本机复测').count(), 0);
    }
    for (const width of [1366, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 920 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      if (width === 1366 || width === 390) {
        await page.screenshot({ path: resolve(runtime, 'noise-' + width + '.png'), fullPage: true });
      }
    }
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    await page.getByRole('link', { name: '返回识别评测' }).click();
    await page.getByRole('heading', { name: '0 dB · 策略对比' }).waitFor();
    assert.deepEqual(errors, []);
    console.log('PASS noise-lab', live ? 'local inference and mismatched report' : 'static, controls and responsive layout', runtime);
  } finally {
    try { if (browser) await browser.close(); } finally { stopWorkbench(server); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
