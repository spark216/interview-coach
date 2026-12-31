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

function frontendFixture() {
  const data = {
    protocol: 'fleurs-cmn-frontend-v1', split: 'cmn_hans_cn/test', engine: 'whisper-cuda',
    revision: 'a'.repeat(64), complete: true, samples: 945, segments: 946, reference_chars: 35655,
    seed: 41, data_sha256: {
      'test.tsv': '5734461648f816181d7dab5fc79204b18c4b9bc2cd5138225b25c72d18385d21',
      'test.tar.gz': '09d19ad18f5d7e91076880807e866cd16abd924c7052b55f71cdae91714fc166',
    },
    sentence_clusters: 349, bootstrap_draws: 10000, warmup_recordings_per_arm: 1, audio_s: 11065.18,
    passed: true, outputs_match: true, arms: {}, configs: {}, note: 'DO_NOT_DISPLAY',
  };
  ['reference', 'vectorized', 'prefix'].forEach((name, index) => {
    data.configs[name] = {
      device: 'cuda', precision: 'float16', beam_size: 5, reuse_encoder: true, reuse_frontend: true,
      cpu_threads: 4, temperature: 0, condition_on_previous_text: false, vad_filter: false, prompt_token_limit: 192,
      audio_frontend: name, speech_gate: true, gate: index === 2 ? 'silero_prefix_v1' : 'silero_whole_clip_v1',
    };
    const total = 300 - 30 * index;
    data.arms[name] = {
      substitutions: 1000, deletions: 700, insertions: 300, errors: 2000,
      exact: 200, empty: 0, cer_delta_ci95: [0, 0],
      cer: 2000 / 35655, cer_ci95: [.04, .07], p50_ms: 200, p95_ms: 450 - index,
      total_s: total, rtf: total / data.audio_s, time_reduction: 1 - total / 300,
      time_reduction_ci95: index ? [.09, .23] : [0, 0], with_failed_parts: 0, different_recordings: 0,
    };
  });
  return data;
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
    const paired = testReport();
    paired.comparisons = [{
      arm: 'grounded', baseline_arm: 'baseline', model_id: paired.results[0].model_id,
      requested_draws: 10000, source_clusters: 2, paired_deltas: {
        mixed_TER: { delta: -.9, ci95: [-1.1, -.6], valid_draws: 10000 },
        term_recall: { delta: null, ci95: null, valid_draws: 0 },
        unspoken_insertion: { delta: 0, ci95: [0, 0], valid_draws: 7510 },
      },
    }];
    const change = page.getByRole('region', { name: '术语配对变化' });
    await file(paired);
    await change.waitFor();
    assert.match(await change.innerText(), /-90.00[\s\S]*-110.00 至 -60.00[\s\S]*7510/);
    assert.doesNotMatch(await change.innerText(), /NaN|Infinity/);
    paired.comparisons[0].paired_deltas.mixed_TER.delta = .9;
    await file(testReport());
    await change.waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    const badCount = testReport();
    badCount.results[1].overall.reference_tokens = 11;
    const mismatch = testReport();
    mismatch.results[1].model_revision = 'different';
    const duplicate = testReport();
    duplicate.results[1].arm = 'baseline';
    const badNumber = testReport();
    badNumber.results[0].overall.token_edits = -1;
    for (const invalid of [badCount, mismatch, duplicate, badNumber, paired, { ...testReport(), holdout_accessed: true },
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
      if (process.env.LINGXI_PAIRED_TERMS) {
        await change.waitFor();
        assert.match(await change.innerText(), /-1.82[\s\S]*\+16.67/);
        for (const width of [1366, 390, 320]) {
          await page.setViewportSize({ width, height: 920 });
          assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
          if (width === 1366) await page.screenshot({ path: resolve(runtime, 'terms-1366.png'), fullPage: true });
        }
      }
    }
    const terms = testReport();
    for (const { overall } of terms.results) {
      Object.assign(overall, { token_substitutions: overall.token_edits - 2, token_deletions: 1, token_insertions: 1,
        reference_term_occurrences: 4, matched_term_occurrences: 3, surplus_term_occurrences: 2,
        predicted_term_occurrences: 5 });
    }
    await file(terms);
    await page.getByText('术语 F1', { exact: true }).first().waitFor();
    assert.match(await page.locator('.bench-columns').innerText(), /60.00%[\s\S]*66.67%/);
    await file(frontendFixture());
    await page.getByText('通过性能验收', { exact: true }).waitFor();
    assert.deepEqual(await bars.allTextContents(), ['300.00 s', '270.00 s', '240.00 s']);
    assert.doesNotMatch(await page.locator('body').innerText(), /DO_NOT_DISPLAY|dont-show-file/);
    await button('P95 耗时').click();
    assert.deepEqual(await bars.allTextContents(), ['450.0 ms', '449.0 ms', '448.0 ms']);
    await button('字错率').click();
    assert.deepEqual(await bars.allTextContents(), Array(3).fill((100 * 2000 / 35655).toFixed(2) + '%'));
    for (const mutate of [
      data => { data.complete = false; }, data => { data.samples = 944; },
      data => { data.arms.prefix.errors++; }, data => { data.configs.reference.beam_size = 1; },
      data => { data.data_sha256['test.tsv'] = '0'.repeat(64); }, data => { data.configs.prefix.vad_filter = true; },
      data => { data.arms.prefix.empty = 1; }, data => { data.arms.prefix.cer_delta_ci95 = [-1, 1]; },
      data => { data.arms.vectorized.total_s++; }, data => { data.arms.prefix.different_recordings = 1; },
      data => { data.arms.prefix.time_reduction_ci95 = [-.01, .23]; },
    ]) {
      const bad = frontendFixture();
      mutate(bad);
      await file(bad);
      await page.getByRole('alert').waitFor();
      await page.getByText('通过性能验收', { exact: true }).waitFor();
      await file(frontendFixture());
      await page.getByRole('alert').waitFor({ state: 'hidden' });
    }
    const slow = frontendFixture();
    slow.arms.prefix.p95_ms = 460;
    slow.passed = false;
    await file(slow);
    await page.getByText('未通过性能验收', { exact: true }).waitFor();
    if (process.env.LINGXI_FLEURS_REPORT) await input.setInputFiles(process.env.LINGXI_FLEURS_REPORT);
    else await file(frontendFixture());
    await page.getByText('通过性能验收', { exact: true }).waitFor();
    await button('总耗时').click();
    for (const width of [1366, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 920 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      if ([1366, 390].includes(width)) {
        await page.screenshot({ path: resolve(runtime, 'frontend-' + width + '.png'), fullPage: true });
      }
    }
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    assert.deepEqual(requests, []);
    await page.reload();
    await page.getByRole('heading', { name: '0 dB · 策略对比' }).waitFor();
    assert.deepEqual(errors, []);
    console.log('Passed synthetic and paired frontend report checks. Evidence at ' + runtime);
  } finally {
    try { if (browser) await browser.close(); } finally { stopWorkbench(server); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
