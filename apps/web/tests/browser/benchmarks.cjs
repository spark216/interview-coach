const assert = require('node:assert/strict');
const { resolve } = require('node:path');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench } = require('./workbench.cjs');

const runtime = createRuntime('benchmarks');
const origin = 'http://127.0.0.1:15189';

function testReport() {
  const arms = ['baseline', 'grounded'];
  return {
    schema_version: 1, paired_cases: 3, models: 1, arms, holdout_accessed: false, is_human_gold_accuracy: false,
    results: arms.map((arm, index) => ({
      model_id: 'ignored-model-name', model_revision: 'fake-revision', arm,
      by: { source_id: { DO_NOT_DISPLAY: {} } },
      overall: {
        samples: 3, speech_cases: 2, nonspeech_cases: 1, token_edits: index ? 3 : 12, reference_tokens: 10,
        reference_term_occurrences: 0, matched_term_occurrences: 0, unspoken_term_case_opportunities: 4,
        unspoken_term_case_insertions: 0, speech_marked_silent: 0, nonspeech_nonempty: 0, failed_predictions: 0,
        latency_samples: index ? 3 : 0, decode_p95_s: index ? .451 : null,
      },
    })),
  };
}

async function main() {
  const server = startWorkbench(runtime, 15189, 18789);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({ channel: 'msedge' });
    const page = await browser.newPage({ viewport: { width: 1366, height: 920 }, reducedMotion: 'reduce' });
    const errors = [];
    page.on('pageerror', error => errors.push(error.name));
    page.setDefaultTimeout(8000);
    await page.goto(origin + '/benchmarks');
    const button = name => page.getByRole('button', { name, exact: true });
    const bars = page.locator('.bench-bar strong');
    await page.getByRole('heading', { name: '0 dB · 策略对比' }).waitFor();
    assert.deepEqual(await bars.allTextContents(), ['41.52%', '39.70%', '39.70%']);
    await button('原始').click();
    assert.deepEqual(await bars.allTextContents(), ['10.30%', '11.52%', '10.30%']);
    await button('20 dB').click();
    assert.deepEqual(await bars.allTextContents(), ['10.61%', '9.70%', '10.61%']);
    await button('10 dB').click();
    assert.deepEqual(await bars.allTextContents(), ['12.12%', '11.21%', '12.12%']);
    await button('0 dB').click();
    await button('术语命中率').click();
    assert.deepEqual(await bars.allTextContents(), ['11.11%', '77.78%', '27.78%']);
    await button('−5 dB').click();
    assert.deepEqual(await bars.allTextContents(), ['0.00%', '50.00%', '5.56%']);
    await button('0 dB').click();
    await button('混合错误率').click();
    for (const width of [1366, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 920 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'Unexpected horizontal overflow');
      if (width === 1366 || width === 390) {
        await page.screenshot({ path: resolve(runtime, 'bench-' + width + '.png'), fullPage: true });
      }
    }
    const input = page.getByLabel('选择评分报告');
    const file = data => input.setInputFiles({ name: 'dont-show-file.json', mimeType: 'application/json',
      buffer: Buffer.isBuffer(data) ? data : Buffer.from(JSON.stringify(data)) });
    const requests = [];
    page.on('request', req => requests.push(req.method()));
    await file(testReport());
    await page.getByRole('heading', { name: '单模型配对报告' }).waitFor();
    assert.deepEqual(await bars.allTextContents(), ['120.00%', '30.00%']);
    assert.doesNotMatch(await page.locator('body').innerText(), /DO_NOT_DISPLAY|dont-show-file|ignored-model/);
    await button('术语命中率').click();
    assert.deepEqual(await bars.allTextContents(), ['—', '—']);
    await button('P95 耗时').click();
    assert.deepEqual(await bars.allTextContents(), ['—', '451 ms']);
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    const badCount = testReport();
    badCount.results[1].overall.reference_tokens = 11;
    const mismatch = testReport();
    mismatch.results[1].model_revision = 'different';
    const duplicate = testReport();
    duplicate.results[1].arm = 'baseline';
    const badNumber = testReport();
    badNumber.results[0].overall.token_edits = -1;
    for (const invalid of [badCount, mismatch, duplicate, badNumber, { ...testReport(), holdout_accessed: true },
      Buffer.from('{'), Buffer.alloc(2 * 1024 * 1024 + 1)]) {
      await file(invalid);
      await page.getByRole('alert').waitFor();
      assert.deepEqual(await bars.allTextContents(), ['—', '451 ms']);
      await file(testReport());
      await page.getByRole('alert').waitFor({ state: 'hidden' });
    }
    if (process.env.LINGXI_TEST_REPORT) {
      await input.setInputFiles(process.env.LINGXI_TEST_REPORT);
      await page.locator('.bench-bar').nth(3).waitFor();
      await button('混合错误率').click();
      assert.deepEqual(await bars.allTextContents(), ['41.52%', '39.70%', '40.30%', '41.52%']);
    }
    assert.deepEqual(requests, []);
    await page.reload();
    await page.getByRole('heading', { name: '0 dB · 策略对比' }).waitFor();
    assert.deepEqual(errors, []);
    console.log('Passed 4 benchmark scenarios. Evidence at ' + runtime);
  } finally {
    try { if (browser) await browser.close(); } finally { stopWorkbench(server); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
