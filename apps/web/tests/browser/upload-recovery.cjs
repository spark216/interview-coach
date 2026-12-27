const assert = require('node:assert/strict');
const { writeFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench, makeFakeMicrophoneWav } = require('./workbench.cjs');

const runtime = createRuntime('upload-recovery');
const sample = resolve(runtime, 'fake-microphone.wav');
const origin = 'http://127.0.0.1:15175';
const audioRoute = '**/api/attempts/*/audio';

async function report(page) {
  const sessionId = new URL(page.url()).pathname.split('/').at(-1);
  const response = await page.request.get(origin + '/api/sessions/' + sessionId + '/report');
  assert.equal(response.status(), 200);
  const result = await response.json();
  assert.equal(result.attempts.length, 1);
  assert.equal(result.attempts[0].manual_transcript, '用合成音轨验证录音恢复。');
  return result.attempts[0];
}

async function expireQueue(page, attemptId) {
  await page.evaluate(attemptId => new Promise((resolve, reject) => {
    const open = indexedDB.open('retest-pending-audio');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const connection = open.result;
      const tx = connection.transaction('recordings', 'readwrite');
      const store = tx.objectStore('recordings');
      const read = store.get(attemptId);
      read.onsuccess = () => {
        if (!read.result) { tx.abort(); return; }
        store.put({ ...read.result, expiresAt: Date.now() - 1000 });
      };
      tx.oncomplete = () => { connection.close(); resolve(); };
      tx.onabort = () => { connection.close(); reject(tx.error || new Error('Recording not queued')); };
    };
  }), attemptId);
}

async function caseRun(browser, name, storeOnServer, finish) {
  const context = await browser.newContext({ permissions: ['microphone'] });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    await page.goto(origin + '/simulation');
    await page.getByRole('button', { name: '开始快速练习' }).click();
    await page.waitForURL('**/sessions/*');
    await page.getByRole('button', { name: '开始录音' }).click();
    await page.getByRole('button', { name: '停止录音' }).waitFor();
    await delay(1400);
    await page.getByRole('button', { name: '停止录音' }).click();
    await page.getByRole('button', { name: '重新录音' }).waitFor();
    await page.locator('textarea').fill('用合成音轨验证录音恢复。');
    await page.getByRole('radio', { name: /部分覆盖/ }).click();
    let injected = 0;
    await page.route(audioRoute, async route => {
      if (route.request().method() !== 'POST') return route.continue();
      injected += 1;
      if (storeOnServer) {
        const saved = await route.fetch();
        assert.equal(saved.status(), 201);
      }
      await route.abort('failed');
    });
    await page.getByRole('button', { name: '回答完毕，保存记录' }).click();
    await page.getByText('录音上传失败', { exact: false }).waitFor();
    assert.equal(injected, 1);
    const initial = await report(page);
    assert.equal(Boolean(initial.audio), storeOnServer);
    if (finish === 'expire') await expireQueue(page, initial.id);

    await page.unroute(audioRoute);
    await page.reload();
    await page.getByText('用合成音轨验证录音恢复。', { exact: true }).waitFor();
    const advance = page.getByRole('button', { name: '进入下一题' });
    if (finish === 'expire') {
      await page.getByText('本题已保存。', { exact: false }).waitFor();
      assert.equal(await page.getByRole('button', { name: '补传录音' }).count(), 0);
    } else {
      await page.getByText('本浏览器保留了待上传录音', { exact: false }).waitFor();
      assert.equal(await advance.isEnabled(), false);
      if (finish === 'retry') {
        const upload = page.waitForResponse(response => response.request().method() === 'POST'
          && new URL(response.url()).pathname.endsWith('/' + initial.id + '/audio'));
        await page.getByRole('button', { name: '补传录音' }).click();
        assert.equal((await upload).status(), 201);
      } else {
        page.once('dialog', dialog => dialog.accept());
        await page.getByRole('button', { name: '放弃待上传录音' }).click();
      }
      await page.getByText('本题已保存。', { exact: false }).waitFor();
    }

    await page.reload();
    await page.getByText('本题已保存。', { exact: false }).waitFor();
    assert.equal(await advance.isEnabled(), true);
    assert.equal(await page.getByRole('button', { name: '补传录音' }).count(), 0);
    const stored = await report(page);
    assert.equal(stored.id, initial.id);
    if (storeOnServer) assert.equal(stored.audio.sha256, initial.audio.sha256);
    const expectAudio = finish === 'retry' || storeOnServer;
    assert.equal(Boolean(stored.audio), expectAudio);
    if (expectAudio) {
      const response = await page.request.get(origin + stored.audio.url, { headers: { Range: 'bytes=0-63' } });
      assert.equal(response.status(), 206);
      assert.equal((await response.body()).length, 64);
    }
    return { name, attempts: 1, audioSaved: expectAudio, advanceEnabled: true };
  } finally {
    await context.close();
  }
}

async function main() {
  makeFakeMicrophoneWav(sample);
  const server = startWorkbench(runtime, 15175, 18775);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({
      channel: 'msedge',
      args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
        '--use-file-for-fake-audio-capture=' + sample],
    });
    const results = [];
    results.push(await caseRun(browser, 'upload_failed_then_retry', false, 'retry'));
    results.push(await caseRun(browser, 'response_lost_then_retry', true, 'retry'));
    results.push(await caseRun(browser, 'discard_queued_copy', true, 'discard'));
    results.push(await caseRun(browser, 'expired_queue_cleanup', false, 'expire'));
    writeFileSync(resolve(runtime, 'results.json'), JSON.stringify(results, null, 2) + '\n');
    console.log(`Passed ${results.length} upload recovery cases. Results at ${runtime}`);
  } finally {
    if (browser) await browser.close();
    stopWorkbench(server);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
