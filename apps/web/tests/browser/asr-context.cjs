const assert = require('node:assert/strict');
const { createServer } = require('node:http');
const { createHash } = require('node:crypto');
const { writeFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench, makeFakeMicrophoneWav } = require('./workbench.cjs');

const runtime = createRuntime('asr-context');
const origin = 'http://127.0.0.1:15186';
const audio = resolve(runtime, 'synthetic-microphone.wav');
const calls = [];
let supportsContext = true;
let failSecondSegment = false;

const upstream = createServer((request, response) => {
  response.setHeader('Content-Type', 'application/json');
  if (request.method === 'GET' && request.url === '/health') {
    response.end(JSON.stringify({ status: 'ready', capabilities: supportsContext ? { asr_context: 'resume-context-v1' } : {} }));
    return;
  }
  const query = new URL(request.url, 'http://127.0.0.1').searchParams;
  let bytes = 0;
  request.on('data', chunk => { bytes += chunk.length; });
  request.on('end', () => {
    const header = request.headers['x-asr-context'];
    const context = header ? JSON.parse(Buffer.from(header, 'base64url').toString('utf8')) : null;
    calls.push({ context, bytes });
    if (failSecondSegment && Number(query.get('start_ms')) === 30000) {
      response.statusCode = 503;
      response.end(JSON.stringify({ error: 'synthetic_segment_failure' }));
      return;
    }
    response.end(JSON.stringify({ request_id: query.get('request_id'), segment_id: query.get('segment_id'),
      status: 'ok', text: '使用 FastAPI 提供接口，用 LoRA 训练。', language_guess: 'mixed', needs_review: true,
      ...(context ? { context_applied: true, context_hash: context.profile_hash, context_version: context.version,
        context_wire_hash: createHash('sha256').update(header).digest('hex') } : {}) }));
  });
});

async function renewalCase(browser) {
  supportsContext = true;
  failSecondSegment = true;
  const context = await browser.newContext({ permissions: ['microphone'] });
  await context.addInitScript(() => {
    const now = Date.now.bind(Date);
    let clock;
    Date.now = () => clock ?? now();
    window.MediaRecorder = class {
      static isTypeSupported() { return false; }
      mimeType = 'audio/wav';
      state = 'inactive';
      constructor() { this.started = now(); clock = this.started; }
      start() { this.state = 'recording'; clock = undefined; }
      stop() {
        this.state = 'inactive';
        const buffer = new ArrayBuffer(44 + 32000 * 31);
        const view = new DataView(buffer);
        const ascii = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
        ascii(0, 'RIFF'); view.setUint32(4, buffer.byteLength - 8, true); ascii(8, 'WAVEfmt ');
        view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
        view.setUint32(24, 16000, true); view.setUint32(28, 32000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
        ascii(36, 'data'); view.setUint32(40, buffer.byteLength - 44, true);
        for (let i = 44; i < buffer.byteLength; i += 2) view.setInt16(i, 1000, true);
        this.ondataavailable({ data: new Blob([buffer], { type: this.mimeType }) });
        clock = this.started + 31000;
        try { this.onstop(); } finally { clock = undefined; }
      }
    };
  });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await page.goto(origin + '/topics/transformer');
    await page.locator('#transcript-transformer').waitFor();
    await page.locator('.resume-context-panel summary').click();
    const resume = page.getByRole('textbox', { name: '项目描述或简历技术部分' });
    await resume.fill('使用 FastAPI 提供接口');
    const previewResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/context');
    await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).check();
    const preview = await (await previewResponse).json();
    await page.getByRole('button', { name: '开始录音', exact: true }).click();
    await page.getByRole('button', { name: '停止录音', exact: true }).click();
    const initialResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/draft');
    await page.getByRole('button', { name: '生成转写', exact: true }).click();
    const initial = await (await initialResponse).json();
    assert.equal(initial.status, 'partial');
    await page.getByText('已在本浏览器暂存七天', { exact: false }).waitFor();
    // Simulate the stale opaque ID left after an API restart. The Python API
    // regression separately exercises actual TTL expiry; hashes remain intact.
    await page.evaluate(() => new Promise((resolve, reject) => {
      const open = indexedDB.open('retest-pending-audio');
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        const tx = db.transaction('drafts', 'readwrite');
        const store = tx.objectStore('drafts');
        const cursor = store.openCursor();
        cursor.onsuccess = () => {
          const entry = cursor.result;
          if (entry) { entry.update({ ...entry.value, draft: { ...entry.value.draft, contextId: 'f'.repeat(32) } }); entry.continue(); }
        };
        tx.oncomplete = () => { db.close(); resolve(); };
        tx.onabort = () => { db.close(); reject(tx.error); };
      };
    }));
    await page.reload();
    await page.getByRole('button', { name: '恢复上次长答草稿' }).click();
    const retry = page.getByRole('button', { name: '补转此段', exact: true });
    await retry.click();
    await page.getByText('术语上下文已过期或服务已重启', { exact: false }).waitFor();
    const before = calls.length;
    await page.locator('.resume-context-panel summary').click();
    await page.getByRole('textbox', { name: '项目描述或简历技术部分' }).fill('使用 Redis 缓存');
    const differentPreview = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/context');
    await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).check();
    await differentPreview;
    await page.locator('.resume-context-terms').getByText('Redis', { exact: true }).waitFor();
    await retry.click();
    await page.getByText('预览术语或语言策略与原草稿不同', { exact: false }).waitFor();
    assert.equal(calls.length, before, 'different profile must not dispatch a segment');
    const samePreviewResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/context');
    await page.getByRole('textbox', { name: '项目描述或简历技术部分' }).fill('使用 FastAPI 提供接口');
    const samePreview = await (await samePreviewResponse).json();
    assert.equal(samePreview.profile.profile_hash, preview.profile.profile_hash);
    assert.notEqual(samePreview.context_id, preview.context_id);
    await page.locator('.resume-context-terms').getByText('FastAPI', { exact: true }).waitFor();
    failSecondSegment = false;
    const recoveredResponse = page.waitForResponse(response => /\/api\/asr\/draft\/segments\/.*\/retry$/.test(new URL(response.url()).pathname));
    await retry.click();
    const recovered = await (await recoveredResponse).json();
    assert.equal(recovered.context_id, samePreview.context_id);
    assert.equal(recovered.context_hash, initial.context_hash);
    assert.equal(recovered.context_language_policy, initial.context_language_policy);
    assert.equal(recovered.context_wire_hash, initial.context_wire_hash);
    assert.equal(recovered.context_effective_hash, initial.context_effective_hash);
    await page.getByRole('list', { name: '分段转写结果' }).locator('li').nth(1).getByText('已转写', { exact: true }).waitFor();
    const mergeCheck = await page.evaluate(async () => {
      const { mergeDraftSegment } = await import('/src/lib/api.ts');
      const part = { id: 'segment', startMs: 0, endMs: 1000, status: 'failed', text: '', languageGuess: 'unknown', needsReview: true, errorMessage: '' };
      const draft = { requestId: 'draft', segmentId: 'recording', contextId: 'old-id', status: 'failed', text: '', languageGuess: 'unknown', needsReview: true,
        contextHash: 'old-audit', contextWireHash: 'old-wire', contextLanguagePolicy: 'auto', contextEffectiveHash: 'same-effective', segments: [part] };
      const recovered = { ...part, status: 'ok', text: 'recovered', contextHash: 'new-audit', contextWireHash: 'new-wire',
        contextLanguagePolicy: 'auto', contextEffectiveHash: 'same-effective' };
      const accepted = mergeDraftSegment(draft, recovered).segments[0].contextHash === 'new-audit';
      const fallback = mergeDraftSegment(draft, { ...recovered, contextApplied: false,
        contextDecision: 'context_decode_failed_keep_unbiased', selectedCandidate: 'baseline' });
      const fallbackTruthful = fallback.contextApplied === false && fallback.contextDecision === 'context_decode_failed_keep_unbiased'
        && fallback.selectedCandidate === 'baseline';
      let mismatchedBlocked = false;
      try { mergeDraftSegment(draft, { ...recovered, contextEffectiveHash: 'different-effective', contextLanguagePolicy: 'en' }); }
      catch { mismatchedBlocked = true; }
      return { accepted, mismatchedBlocked, fallbackTruthful };
    });
    assert.deepEqual(mergeCheck, { accepted: true, mismatchedBlocked: true, fallbackTruthful: true });
    return { stale_context_injected: true, different_profile_blocked: true, identical_profile_rebound: true,
      successful_segment_preserved: true, same_effective_terms_with_changed_audit_accepted: true };
  } finally { await context.close(); }
}

async function main() {
  makeFakeMicrophoneWav(audio);
  await new Promise(resolve => upstream.listen(0, '127.0.0.1', resolve));
  const server = startWorkbench(runtime, 15186, 18796, `http://127.0.0.1:${upstream.address().port}`);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({ channel: 'msedge', args: [
      '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${audio}`,
    ] });
    const context = await browser.newContext({ permissions: ['microphone'], viewport: { width: 390, height: 844 } });
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    await page.goto(origin + '/topics/transformer', { waitUntil: 'domcontentloaded' });
    await page.locator('#transcript-transformer').waitFor();
    assert.equal(await page.locator('textarea').count(), 1);
    await page.locator('.resume-context-panel summary').click();
    const resume = page.getByRole('textbox', { name: '项目描述或简历技术部分' });
    await resume.fill('SYNTHETICPRIVATE：使用 LoRA 微调模型，用 FastAPI 提供服务，以 Redis 缓存。');
    const previewResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/context');
    await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).check();
    const preview = await (await previewResponse).json();
    await page.locator('.resume-context-terms').getByText('FastAPI', { exact: true }).waitFor();
    assert(preview.profile.hotwords.includes('FastAPI'));
    const suggestion = page.locator('.resume-context-panel fieldset input[type=checkbox]').first();
    let confirmed = false;
    if (await suggestion.count()) {
      const refreshed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/context');
      await suggestion.check();
      assert.equal((await refreshed).status(), 200);
      confirmed = true;
    }
    await page.getByRole('button', { name: '开始录音', exact: true }).click();
    await page.getByRole('button', { name: '停止录音', exact: true }).waitFor();
    await delay(1100);
    await page.getByRole('button', { name: '停止录音', exact: true }).click();
    await page.getByRole('button', { name: '重新录音', exact: true }).waitFor();
    const editor = page.locator('#transcript-transformer');
    await editor.fill('原有人工稿应保留');
    const draftResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/draft');
    await page.getByRole('button', { name: '生成转写', exact: true }).click();
    const draft = await (await draftResponse).json();
    assert.equal(draft.context_applied, true);
    await page.getByText('已应用简历术语', { exact: true }).waitFor();
    assert.equal(await editor.inputValue(), '原有人工稿应保留');
    assert.equal(calls.length, 1);
    assert(calls[0].context.hotwords.includes('FastAPI'));
    assert(!JSON.stringify(calls[0]).includes('SYNTHETICPRIVATE'));
    assert(!Object.keys(calls[0].context).includes('resume_text'));
    assert.equal(calls[0].context.profile_hash, draft.context_hash);
    await page.screenshot({ path: resolve(runtime, 'context-preview.png'), fullPage: true });

    supportsContext = false;
    const failedResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/draft');
    await page.getByRole('button', { name: '生成转写', exact: true }).click();
    assert.equal((await failedResponse).status(), 409);
    await page.getByText('当前识别服务不支持简历术语。', { exact: false }).waitFor();
    assert.equal(calls.length, 1, 'unsupported service must not receive audio or automatic retries');
    await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).uncheck();
    const plainResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/draft');
    await page.getByRole('button', { name: '重试生成', exact: true }).click();
    const plain = await (await plainResponse).json();
    assert.equal(plain.status, 'ok');
    assert.equal(calls.length, 2);
    assert.equal(calls[1].context, null);
    assert.equal(await editor.inputValue(), '原有人工稿应保留');

    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.locator('.resume-context-panel summary').click();
    assert.equal(await page.getByRole('textbox', { name: '项目描述或简历技术部分' }).inputValue(), '');
    assert.equal(await page.getByRole('checkbox', { name: '提取并使用简历术语', exact: true }).isChecked(), false);
    const renewal = await renewalCase(browser);
    const results = { synthetic_only: true, preview_and_aliases: true, suggestion_confirmed: confirmed,
      context_acknowledged: true, original_manual_text_preserved: true, unsupported_preflight_no_audio: true,
      explicit_plain_fallback: true, resume_cleared_on_reload: true, renewal, asr_requests: calls.length };
    writeFileSync(resolve(runtime, 'results.json'), JSON.stringify(results, null, 2) + '\n');
    console.log('PASS ' + JSON.stringify(results));
    console.log('Evidence at ' + runtime);
    await context.close();
  } finally {
    upstream.close();
    if (browser) await browser.close();
    stopWorkbench(server);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
