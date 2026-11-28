const assert = require('node:assert/strict');
const { writeFileSync } = require('node:fs');
const { createServer } = require('node:http');
const { resolve } = require('node:path');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench } = require('./workbench.cjs');

const runtime = createRuntime('segment-ui');
const origin = 'http://127.0.0.1:15176';
const lookFor = {
  ok: '已转写', silence: '静音', failed: '识别失败', not_attempted: '未尝试',
};
const upstreamCalls = [];
let responses = {};

function fixture(request, response) {
  if (request.method === 'GET' && request.url === '/health') {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({ status: 'ready' }));
    return;
  }
  const query = new URL(request.url, 'http://127.0.0.1').searchParams;
  const start = Number(query.get('start_ms'));
  const end = Number(query.get('end_ms'));
  let byteCount = 0;
  request.on('data', chunk => { byteCount += chunk.length; });
  request.on('end', () => {
    const variant = responses[start] ?? 'ok';
    upstreamCalls.push({ start, end, byteCount, variant });
    const status = variant === 'timeout' ? 408 : variant === 'failed' ? 503 : 200;
    response.writeHead(status, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify({
      segment_id: query.get('segment_id'), request_id: query.get('request_id'),
      status: variant, language_guess: start === 0 ? 'en' : 'zh', needs_review: false,
      text: variant === 'ok' ? `Fixture result ${start}` : '',
    }));
  });
}

async function installRecording(context, seconds) {
  await context.addInitScript(duration => {
    const now = Date.now.bind(Date);
    let recordingClock;
    Date.now = () => recordingClock ?? now();
    class TestRecorder {
      static isTypeSupported() { return false; }
      mimeType = 'audio/wav';
      state = 'inactive';
      constructor() {
        this.started = now();
        recordingClock = this.started;
      }
      start() {
        this.state = 'recording';
        recordingClock = undefined;
      }
      stop() {
        this.state = 'inactive';
        const buffer = new ArrayBuffer(44 + 32000 * duration);
        const wav = new DataView(buffer);
        const ascii = (offset, text) => {
          for (let index = 0; index < text.length; index++) wav.setUint8(offset + index, text.charCodeAt(index));
        };
        ascii(0, 'RIFF');
        wav.setUint32(4, buffer.byteLength - 8, true);
        ascii(8, 'WAVEfmt ');
        wav.setUint32(16, 16, true);
        wav.setUint16(20, 1, true);
        wav.setUint16(22, 1, true);
        wav.setUint32(24, 16000, true);
        wav.setUint32(28, 32000, true);
        wav.setUint16(32, 2, true);
        wav.setUint16(34, 16, true);
        ascii(36, 'data');
        wav.setUint32(40, buffer.byteLength - 44, true);
        for (let index = 44; index < buffer.byteLength; index += 2) wav.setInt16(index, 1000, true);
        this.ondataavailable({ data: new Blob([buffer], { type: this.mimeType }) });
        recordingClock = this.started + duration * 1000;
        try { this.onstop(); } finally { recordingClock = undefined; }
      }
    }
    window.MediaRecorder = TestRecorder;
  }, seconds);
}

async function exercise(browser, options) {
  const { seconds, outcomes, expectedStatus, expectedParts, simulate = false, save = false } = options;
  responses = outcomes || {};
  upstreamCalls.length = 0;
  const context = await browser.newContext({ permissions: ['microphone'], viewport: { width: 375, height: 840 } });
  try {
    await installRecording(context, seconds);
    const page = await context.newPage();
    page.setDefaultTimeout(25000);
    if (simulate) {
      await page.goto(origin + '/simulation', { waitUntil: 'domcontentloaded' });
      await page.getByRole('button', { name: '开始快速练习' }).click();
      await page.waitForURL('**/sessions/*');
    } else {
      await page.goto(origin + '/topics/transformer', { waitUntil: 'domcontentloaded' });
    }
    await page.getByRole('button', { name: '开始录音' }).click();
    await page.getByRole('button', { name: '停止录音' }).click();
    await page.getByRole('button', { name: '重新录音' }).waitFor();
    if (save) await page.locator('textarea').fill('录音生成草稿前已填写的手稿。');
    const generate = page.getByRole('button', { name: '生成转写', exact: true });
    if (seconds > 120) {
      await page.getByText('录音超过 120 秒。', { exact: false }).waitFor();
      assert.equal(await generate.isEnabled(), false);
      assert.equal(upstreamCalls.length, 0);
      return { seconds, blocked: true };
    }
    const incoming = page.waitForResponse(response => new URL(response.url()).pathname === '/api/asr/draft');
    await generate.click();
    const response = await incoming;
    assert.equal(response.status(), 200);
    assert.equal(new URL(response.url()).searchParams.get('segmented'), seconds > 30 ? 'true' : null);
    const data = await response.json();
    assert.equal(data.status, expectedStatus);
    assert.equal(upstreamCalls.every(part => part.byteCount > 44 && part.byteCount <= 1024 * 1024), true);
    const segments = page.getByRole('list', { name: '分段转写结果' });
    if (seconds > 30) {
      await segments.waitFor();
      assert.equal(await segments.locator('li').count(), expectedParts.length);
      for (const [index, status] of expectedParts.entries()) {
        await segments.locator('li').nth(index).getByText(lookFor[status], { exact: true }).waitFor();
      }
      assert.deepEqual(data.segments.map(part => part.status), expectedParts);
      assert.equal(data.duration_ms, seconds * 1000);
      assert.match(await segments.locator('li').last().textContent(), /至 \d\d:\d\d\.\d{3}/);
    }
    const apply = page.getByRole('button', { name: '使用草稿并修订', exact: true });
    if (expectedStatus === 'partial') await page.getByText('部分录音未识别。', { exact: false }).waitFor();
    if (expectedStatus === 'failed') await page.getByText('未生成可用文本', { exact: false }).waitFor();
    const hasText = expectedStatus === 'ok' || expectedParts.includes('ok');
    if (hasText) {
      if (save) {
        assert.equal(await page.locator('textarea').inputValue(), '录音生成草稿前已填写的手稿。');
        page.once('dialog', dialog => dialog.accept());
      }
      await apply.click();
      assert.equal(await page.locator('textarea').inputValue(), data.text);
    } else {
      assert.equal(await apply.count(), 0);
    }
    if (save) {
      assert.match(data.text, /待补转 30000–60000 ms/);
      const editor = page.locator('textarea');
      const missing = '[待补转 30000–60000 ms]';
      const revised = '我已修改第一段。\n' + missing + '\n第三段保留人工修订。';
      await editor.fill(revised);
      await page.getByText('已在本浏览器暂存七天', { exact: false }).waitFor();
      await page.evaluate(() => {
        navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('Denied', 'NotAllowedError'); };
      });
      await page.getByRole('button', { name: '重新录音' }).click();
      await page.getByText('麦克风权限未开启。', { exact: false }).waitFor();
      await page.getByRole('button', { name: '重新录音' }).waitFor();
      assert.equal(await editor.inputValue(), revised);
      assert.equal(await page.locator('audio').count(), 1);
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.getByRole('button', { name: '恢复上次长答草稿' }).click();
      assert.equal(await editor.inputValue(), revised);
      await page.getByRole('button', { name: '重新录音' }).waitFor();
      responses = {};
      const retried = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/retry'));
      await segments.locator('li').nth(1).getByRole('button', { name: '补转此段' }).click();
      assert.equal((await retried).status(), 200);
      await segments.locator('li').nth(1).getByRole('button', { name: '填入此段' }).waitFor();
      assert.equal(upstreamCalls.length, 4);
      assert.deepEqual(upstreamCalls.map(call => call.start), [0, 30000, 60000, 30000]);
      assert.equal(await editor.inputValue(), revised);
      await segments.locator('li').nth(1).getByRole('button', { name: '填入此段' }).click();
      const finalText = revised.replace(missing, 'Fixture result 30000');
      assert.equal(await editor.inputValue(), finalText);
      await page.locator('textarea').fill(finalText);
      await page.getByRole('radio', { name: /部分覆盖/ }).click();
      const uploaded = page.waitForResponse(response => response.request().method() === 'POST'
        && /\/api\/attempts\/[^/]+\/audio$/.test(new URL(response.url()).pathname));
      await page.getByRole('button', { name: '回答完毕，保存记录' }).click();
      const stored = await uploaded;
      assert.equal(stored.status(), 201);
      const answer = await stored.json();
      assert.equal(answer.manual_transcript, finalText);
      assert.equal(answer.audio.size, 32000 * seconds + 44);
      await page.reload({ waitUntil: 'domcontentloaded' });
      assert.equal(await page.getByRole('button', { name: '恢复上次长答草稿' }).count(), 0);
      const storedCopies = await page.evaluate(() => new Promise((resolve, reject) => {
        const request = indexedDB.open('retest-pending-audio');
        request.onerror = () => reject(request.error);
        request.onsuccess = () => {
          const db = request.result;
          const read = db.transaction('drafts').objectStore('drafts').count();
          read.onsuccess = () => { db.close(); resolve(read.result); };
          read.onerror = () => { db.close(); reject(read.error); };
        };
      }));
      assert.equal(storedCopies, 0);
      await page.getByRole('button', { name: '加载并回放录音' }).click();
      const playback = page.locator('audio');
      await playback.evaluate(async element => {
        element.muted = true;
        await element.play();
      });
      await page.waitForFunction(() => {
        const audio = document.querySelector('audio');
        return audio.duration >= 90 && audio.currentTime > 0.15;
      });
      const session = new URL(page.url()).pathname.split('/').at(-1);
      const report = await (await page.request.get(origin + '/api/sessions/' + session + '/report')).json();
      assert.equal(report.attempts.length, 1);
      assert.equal(report.attempts[0].manual_transcript, finalText);
    }
    return { seconds, simulate, status: data.status, parts: expectedParts, upstreamCalls: upstreamCalls.length, saved: save };
  } finally {
    await context.close();
  }
}

async function main() {
  const upstream = createServer(fixture);
  await new Promise(resolve => upstream.listen(0, '127.0.0.1', resolve));
  const server = startWorkbench(runtime, 15176, 18776, `http://127.0.0.1:${upstream.address().port}`);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({ channel: 'msedge',
      args: ['--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
    const results = [];
    for (const test of [
      { seconds: 30, expectedStatus: 'ok', expectedParts: [] },
      { seconds: 31, expectedStatus: 'ok', expectedParts: ['ok', 'ok'] },
      { seconds: 90, expectedStatus: 'partial', expectedParts: ['ok', 'failed', 'ok'],
        outcomes: { 30000: 'failed' }, simulate: true, save: true },
      { seconds: 90, expectedStatus: 'partial', expectedParts: ['ok', 'failed', 'not_attempted'],
        outcomes: { 30000: 'timeout' } },
      { seconds: 31, expectedStatus: 'partial', expectedParts: ['silence', 'failed'],
        outcomes: { 0: 'silence', 30000: 'failed' } },
      { seconds: 31, expectedStatus: 'failed', expectedParts: ['failed', 'failed'],
        outcomes: { 0: 'failed', 30000: 'failed' } },
      { seconds: 121 },
    ]) {
      const result = await exercise(browser, test);
      results.push(result);
      console.log('PASS ' + JSON.stringify(result));
    }
    writeFileSync(resolve(runtime, 'results.json'), JSON.stringify(results, null, 2) + '\n');
    console.log(`Passed ${results.length} segmented draft cases. Results at ${runtime}`);
  } finally {
    upstream.close();
    if (browser) await browser.close();
    stopWorkbench(server);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
