// Optional integration test: a local ASR snapshot and a hash-bound synthetic WAV are required.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFileSync, writeFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench } = require('./workbench.cjs');

const root = resolve(__dirname, '../../../..');
const origin = 'http://127.0.0.1:15187';
const runtime = createRuntime('local-asr');
const gpu = process.argv.includes('--cuda');
const dual = process.argv.includes('--sensevoice');

function selectInput() {
  if (!process.env.LINGXI_SYNTHETIC_DIR) throw new Error('Set LINGXI_SYNTHETIC_DIR to the bound synthetic benchmark directory.');
  const folder = resolve(root, process.env.LINGXI_SYNTHETIC_DIR);
  const manifest = readFileSync(resolve(folder, 'audio_manifest.jsonl'), 'utf8').trim().split(/\r?\n/).map(line => JSON.parse(line));
  const row = manifest.find(item => item.split === 'synthetic_dev' && item.variant === 'original_tts' && item.duration_s >= 3);
  assert.ok(row && /^[a-zA-Z0-9_-]+$/.test(row.case_id));
  assert.equal(row.path, 'audio/' + row.case_id + '.wav');
  const file = resolve(folder, row.path);
  assert.equal(createHash('sha256').update(readFileSync(file)).digest('hex'), row.audio_sha256);
  return file;
}

async function ready(server) {
  await waitForTopics(server, origin);
  for (let i = 0; i < 90; i++) {
    if (server.exitCode !== null) throw new Error('ASR process exited');
    const models = await (await fetch(origin + '/api/models/status')).json();
    const asr = models.capabilities.find(row => row.capability === 'asr');
    if (asr.ready && asr.version?.startsWith('faster-whisper-' + (gpu ? 'cuda-' : 'cpu-'))) return asr;
    await delay(300);
  }
  throw new Error('The requested local Whisper device did not become ready');
}

async function main() {
  const audio = selectInput();
  // Do not send even synthetic prompts to an optional user-configured term model.
  process.env.RETEST_TERM_AGENT_URL = '';
  process.env.RETEST_LOCAL_ASR_PORT = '18797';
  process.env.RETEST_SENSEVOICE_PORT = '18807';
  const server = startWorkbench(runtime, 15187, 18787, '', [
    gpu ? '--gpu-asr' : '--local-asr', ...(dual ? ['--sensevoice'] : []),
  ]);
  let browser;
  try {
    const asr = await ready(server);
    assert.deepEqual(asr.queue, { active: 0, waiting: 0, max_waiting: 3, rejected: 0, expired: 0 });
    browser = await chromium.launch({ channel: 'msedge', args: [
      '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
      '--use-file-for-fake-audio-capture=' + audio,
    ] });
    const context = await browser.newContext({ permissions: ['microphone'], viewport: { width: 1280, height: 920 } });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.name));
    await page.goto(origin + '/topics/transformer');
    const picker = page.getByRole('combobox', { name: '识别模型' });
    if (dual) {
      await picker.waitFor();
      assert.equal(await picker.inputValue(), 'sensevoice');
      assert.equal(await page.locator('.resume-context-panel').count(), 0);
      assert.match(await picker.locator('option[value="whisper"]').innerText(), gpu ? /GPU FP16/ : /CPU INT8/);
      await picker.selectOption('whisper');
    }
    await page.locator('.resume-context-panel summary').click();
    await page.getByRole('textbox', { name: '项目描述或简历技术部分' }).fill('用 HNSW 和 FAISS 做检索，通过 BM25 召回，用 reranker 排序。');
    await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).check();
    await page.locator('.resume-context-terms').getByText('FAISS', { exact: true }).waitFor();
    await page.getByRole('button', { name: '开始录音', exact: true }).click();
    await page.getByRole('button', { name: '停止录音', exact: true }).waitFor();
    await delay(6100);
    await page.getByRole('button', { name: '停止录音', exact: true }).click();
    await page.getByRole('button', { name: '重新录音', exact: true }).waitFor();
    const editor = page.locator('#transcript-transformer');
    await editor.fill('保留人工修订');
    const pending = page.waitForResponse(r => new URL(r.url()).pathname === '/api/asr/draft');
    await page.getByRole('button', { name: '生成转写', exact: true }).click();
    const response = await pending;
    const draft = await response.json();
    assert.equal(response.status(), 200, draft.error?.code);
    assert.equal(draft.status, 'ok');
    assert.equal(draft.context_applied, true);
    assert.equal(draft.context_decode_performed, true);
    assert.ok(['baseline', 'context'].includes(draft.selected_candidate));
    assert.ok(draft.text.length > 0);
    assert.equal(await editor.inputValue(), '保留人工修订');
    await page.locator('.asr-draft-preview > blockquote').waitFor();
    assert.equal(draft.engine_version, asr.version);
    if (dual) {
      assert.equal(draft.engine, 'whisper');
      await picker.selectOption('sensevoice');
      const again = page.waitForResponse(r => new URL(r.url()).pathname === '/api/asr/draft');
      await page.getByRole('button', { name: '用所选模型重转' }).click();
      const alternate = await (await again).json();
      assert.equal(alternate.engine, 'sensevoice');
      assert.equal(alternate.engine_version, 'sensevoice-small-cpu-int8-v1');
      assert.equal(alternate.status, 'ok');
      assert.equal(alternate.segment_id, draft.segment_id.replace(/^retest-/, 'sensevoice-'));
      assert.equal(alternate.context_id, undefined);
      assert.equal(await editor.inputValue(), '保留人工修订');
      await page.locator('.asr-compare summary').click();
      assert.equal(await page.locator('.asr-compare blockquote').textContent(), draft.text);
      assert.equal(await page.locator('.asr-draft-preview > blockquote').textContent(), alternate.text);
      for (const width of [1280, 390, 320]) {
        await page.setViewportSize({ width, height: 900 });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
        await page.screenshot({ path: resolve(runtime, 'compare-' + width + '.png'), fullPage: true });
      }
    }
    await page.goto(origin + '/models');
    await page.getByText(asr.version, { exact: true }).waitFor();
    const panel = page.locator('.asr-metrics').filter({ hasText: dual ? 'Whisper' : '转写性能' });
    await panel.getByText('P95 耗时', { exact: true }).waitFor();
    const models = await (await fetch(origin + '/api/models/status')).json();
    const metrics = models.capabilities.find(row => row.capability === 'asr').recent;
    if (dual) {
      const sense = models.capabilities.find(row => row.capability === 'asr_sensevoice');
      assert.equal(sense.recent.samples, 1);
      assert.equal(sense.recent.failed, 0);
      assert.equal(sense.version, 'sensevoice-small-cpu-int8-v1');
      await page.locator('.asr-metrics').filter({ hasText: 'SenseVoice Small' }).getByText('P95 耗时').waitFor();
    }
    assert.equal(metrics.samples, 1);
    assert.equal(metrics.failed, 0);
    assert.equal(metrics.fallbacks, 0);
    assert.ok(metrics.p95_ms >= metrics.p50_ms && metrics.p50_ms > 0);
    assert.ok(metrics.queue_p95_ms >= metrics.queue_p50_ms && metrics.queue_p50_ms >= 0);
    await panel.locator('.asr-queue').getByText('模型空闲').waitFor();
    await panel.locator('.asr-queue').getByText('排队超时 0 次').waitFor();
    await panel.locator('.asr-waits').filter({ hasText: /排队时间/ }).waitFor();
    assert.ok(metrics.encoder_calls > 0);
    const reuse = process.env.RETEST_WHISPER_REUSE || (gpu ? 'frontend' : 'none');
    assert.equal(metrics.feature_reuses, reuse === 'frontend' ? 1 : 0);
    assert.equal(metrics.language_reuses, reuse === 'frontend' ? 1 : 0);
    assert.equal(metrics.encoder_reuses > 0, reuse !== 'none');
    await page.locator('.encoder-totals').waitFor();
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 900 });
      if (width < 900) {
        await page.locator('.sidebar').waitFor({ state: 'hidden' });
        assert.ok(await page.locator('.model-table-wrap').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const tools = page.getByRole('dialog', { name: '语音工具' });
        await page.getByRole('button', { name: '语音工具' }).click();
        await tools.getByRole('link', { name: '模型状态' }).waitFor();
        await page.keyboard.press('Escape');
        await tools.waitFor({ state: 'hidden' });
      }
      await page.screenshot({ path: resolve(runtime, 'status-' + width + '.png'), fullPage: true });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    }
    assert.deepEqual(errors, []);
    const summary = { version: asr.version, dual, synthetic: true, context: draft.context_decision, metrics };
    writeFileSync(resolve(runtime, 'results.json'), JSON.stringify(summary, null, 2));
    console.log('PASS local ASR', JSON.stringify(summary));
  } finally {
    try { if (browser) await browser.close(); } finally { stopWorkbench(server); }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
