const assert = require('node:assert/strict');
const { readFileSync, writeFileSync } = require('node:fs');
const { createServer, request: httpRequest } = require('node:http');
const { resolve } = require('node:path');
const { performance } = require('node:perf_hooks');
const { setTimeout: delay } = require('node:timers/promises');
const { gunzipSync } = require('node:zlib');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench, makeFakeMicrophoneWav } = require('./workbench.cjs');

const gpu = process.argv.includes('--gpu');
const runtime = createRuntime(gpu ? 'project-follow-up-gpu' : 'project-follow-up');
const webPort = gpu ? 15179 : 15178;
const origin = `http://127.0.0.1:${webPort}`;
const evidence = '我负责实现了笔记检索，用固定查询验证排序';
const calls = [];
let proxyMode = '';
const tts = gpu && Boolean(process.env.RETEST_TTS_URL);
const measurePlayback = !gpu || tts;
const speechCalls = [];
let speechUnavailable = false;

async function modelTestProxy() {
  const upstream = process.env.RETEST_LLM_URL;
  assert(upstream && process.env.RETEST_LLM_TOKEN);
  const proxy = createServer(async (request, response) => {
    try {
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      const body = Buffer.concat(chunks);
      const call = { input: JSON.parse(body.toString()), mode: proxyMode };
      calls.push(call);
      assert.equal(request.method, 'POST');
      assert.equal(request.url, '/v1/project-follow-up');
      assert.equal(request.headers['x-retest-llm-token'] === process.env.RETEST_LLM_TOKEN, true);
      if (proxyMode === 'disconnect') {
        response.destroy();
        return;
      }
      const upstreamResponse = await fetch(upstream + request.url, {
        method: 'POST', body, signal: AbortSignal.timeout(7000),
        headers: { 'Content-Type': 'application/json', 'X-Retest-LLM-Token': process.env.RETEST_LLM_TOKEN },
      });
      const payload = await upstreamResponse.json();
      call.upstreamStatus = upstreamResponse.status;
      call.decision = payload.decision;
      call.engine = payload.engine;
      if (call.mode === 'timeout') await delay(4700);
      if (!response.destroyed) {
        response.writeHead(upstreamResponse.status, { 'Content-Type': 'application/json' });
        response.end(JSON.stringify(payload));
      }
    } catch {
      if (!response.destroyed) response.writeHead(502).end();
    }
  });
  await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve));
  process.env.RETEST_LLM_URL = `http://127.0.0.1:${proxy.address().port}`;
  return proxy;
}

async function speechTestProxy() {
  const upstream = process.env.RETEST_TTS_URL;
  const proxy = createServer(async (request, response) => {
    try {
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      const body = Buffer.concat(chunks);
      const call = { input: JSON.parse(body.toString()), upstream: false };
      speechCalls.push(call);
      assert.equal(request.url, '/v1/question-audio');
      assert.equal(request.headers['x-retest-tts-token'] === process.env.RETEST_TTS_TOKEN, true);
      if (speechUnavailable) {
        response.destroy();
        return;
      }
      const reply = await new Promise((resolve, reject) => {
        const forwarded = httpRequest(upstream + request.url, {
          method: 'POST', signal: AbortSignal.timeout(18000), headers: {
            'Content-Type': 'application/json', 'Content-Length': body.length, 'Accept-Encoding': 'gzip',
            'X-Retest-TTS-Token': process.env.RETEST_TTS_TOKEN,
          },
        }, async incoming => {
          try {
            assert.equal(incoming.statusCode, 200);
            const encoding = incoming.headers['content-encoding'];
            assert.equal(encoding, 'gzip');
            response.writeHead(200, {
              'Content-Type': 'audio/wav', 'Content-Encoding': encoding,
              'Content-Length': incoming.headers['content-length'],
            });
            response.flushHeaders();
            const chunks = [];
            for await (const chunk of incoming) {
              chunks.push(chunk);
              if (!response.destroyed) response.write(chunk);
            }
            resolve(Buffer.concat(chunks));
          } catch (error) { reject(error); }
        });
        forwarded.on('error', reject);
        forwarded.end(body);
      });
      const audio = gunzipSync(reply);
      assert.equal(audio.toString('ascii', 0, 4), 'RIFF');
      assert(audio.subarray(44).some(value => value !== 0));
      assert(reply.length < audio.length);
      call.upstream = true;
      call.bytes = audio.length;
      call.wireBytes = reply.length;
      writeFileSync(resolve(runtime, 'synthetic-question.wav'), audio);
      response.end();
    } catch {
      if (!response.destroyed) {
        if (response.headersSent) response.destroy();
        else response.writeHead(502).end();
      }
    }
  });
  await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve));
  process.env.RETEST_TTS_URL = `http://127.0.0.1:${proxy.address().port}`;
  return proxy;
}

async function post(page, path, data, expected = 200) {
  const response = await page.request.post(origin + path, { data });
  assert.equal(response.status(), expected);
  return response.json();
}

async function prepareProject(page) {
  let session = await post(page, '/api/sessions', { mode: 'standard' }, 201);
  const path = `/api/sessions/${session.id}`;
  while (session.current_question.id !== 'project-main') {
    const saved = await post(page, path + '/answers', {
      expected_revision: session.revision, self_score: 1, manual_transcript: '合成练习回答。',
    }, 201);
    session = await post(page, path + '/advance', { expected_revision: saved.session.revision });
  }
  await page.goto(origin + `/sessions/${session.id}`);
  return { id: session.id, path };
}

async function saveAnswer(page, transcript) {
  await page.locator('#session-transcript').fill(transcript);
  await page.getByRole('radio', { name: /部分覆盖/ }).click();
  await page.getByRole('button', { name: '回答完毕，保存记录' }).click();
  await page.getByText('本题已保存。进入下一题不会覆盖这条记录。', { exact: true }).waitFor();
}

async function exercise(browser, test) {
  const page = await browser.newPage();
  page.setDefaultTimeout(15000);
  try {
    const { id, path } = await prepareProject(page);
    const followUp = page.getByRole('button', { name: gpu ? '使用 GPU 证据追问' : '使用模拟证据追问' });
    assert.equal(await followUp.count(), 0);
    if (measurePlayback && test.mode === 'anchored') {
      await page.getByRole('button', { name: '开始录音' }).click();
      await page.getByRole('button', { name: '停止录音' }).waitFor();
      await delay(850);
      await page.getByRole('button', { name: '停止录音' }).click();
      await page.getByRole('button', { name: '重新录音' }).waitFor();
    }
    await saveAnswer(page, test.transcript);
    const callCountBefore = calls.length;
    proxyMode = test.proxyMode || '';
    const started = performance.now();
    const advance = page.waitForResponse(reply => new URL(reply.url()).pathname === path + '/advance');
    await followUp.click();
    const advanceReply = await advance;
    assert.equal(advanceReply.status(), 200);
    const selected = (await advanceReply.json()).project_follow_up;
    assert.equal(selected?.mode, test.mode, `Unexpected follow-up mode for ${test.reason}: ${selected?.reason}`);
    const expected = page.getByText(test.heading, { exact: false });
    await expected.waitFor();
    const browserMs = Math.round(performance.now() - started);
    const session = await (await page.request.get(origin + path)).json();
    assert.equal(session.project_follow_up.mode, test.mode);
    assert.equal(session.project_follow_up.reason, test.reason);
    let playbackStopped = false;
    if (test.mode === 'anchored') assert.equal(session.project_follow_up.quote, evidence);
    await page.reload();
    await expected.waitFor();
    if (!gpu && test.mode === 'anchored') {
      await page.getByRole('button', { name: '试听模拟音频' }).click();
      await page.waitForFunction(() => document.querySelector('audio')?.currentTime > 0.1);
      await page.getByRole('button', { name: '停止播放' }).click();
      assert.equal(await page.locator('audio').evaluate(audio => audio.paused && audio.currentTime === 0), true);
      playbackStopped = true;
    }
    let speechTest = null;
    if (tts && (test.mode === 'anchored' || test.upstreamDecision === 'clarify')) {
      const before = speechCalls.length;
      speechUnavailable = test.mode === 'clarify';
      const start = performance.now();
      const response = page.waitForResponse(reply => new URL(reply.url()).pathname === path + '/question-audio');
      await page.getByRole('button', { name: '朗读题目' }).click();
      assert.equal((await response).status(), speechUnavailable ? 503 : 200);
      if (speechUnavailable) {
        await page.getByText('暂时无法朗读，请继续阅读题目。').waitFor();
        await page.locator('blockquote').filter({ hasText: session.current_question.prompt }).waitFor();
      } else {
        await page.waitForFunction(() => document.querySelector('audio')?.currentTime > 0.15);
        playbackStopped = true;
        await page.getByRole('button', { name: '停止播放' }).click();
        assert(await page.locator('audio').evaluate(audio => audio.duration > 0.5 && audio.paused && audio.currentTime === 0));
      }
      const receivedSpeech = speechCalls.slice(before);
      assert.deepEqual(receivedSpeech.map(call => call.input), [{ text: session.current_question.prompt }]);
      assert.equal(receivedSpeech[0].upstream, !speechUnavailable);
      speechTest = { backendUnavailable: speechUnavailable, bytes: receivedSpeech[0].bytes ?? 0,
        wireBytes: receivedSpeech[0].wireBytes ?? 0,
        observedMs: Math.round(performance.now() - start) };
    }
    await saveAnswer(page, '我会固定查询集，记录排序变化和一次失败案例。');
    await page.getByRole('button', { name: '完成并查看复盘' }).click();
    await page.waitForURL(`**/reviews/${id}`);
    const report = await (await page.request.get(origin + path + '/report')).json();
    assert.equal(report.attempts.length, 8);
    const record = report.attempts.find(attempt => attempt.question_id === 'project-baseline');
    assert.equal(record.question_prompt, session.current_question.prompt);
    assert.deepEqual(record.project_follow_up, session.project_follow_up);
    await page.getByRole('navigation', { name: '逐题记录' }).getByRole('button').last().click();
    await page.getByRole('heading', { name: record.question_prompt, exact: true }).waitFor();
    if (measurePlayback) {
      const download = page.waitForEvent('download');
      await page.getByRole('button', { name: '导出时延记录' }).click();
      const timing = JSON.parse(readFileSync(await (await download).path(), 'utf8'));
      assert.equal(timing.session_id, id);
      assert.equal(timing.mode, gpu ? 'server-experiment' : 'fixture');
      assert.equal(timing.routing, test.mode);
      assert(!JSON.stringify(timing).includes(test.transcript));
      if (test.mode === 'anchored') {
        assert.equal(timing.playback_started, true);
        assert.equal(timing.playback_stopped, true);
        assert.ok(Number.isInteger(timing.ms.answer_stop_to_playing));
        assert.ok(Number.isInteger(timing.ms.answer_confirm_to_playing));
        assert.ok(timing.ms.answer_stop_to_playing >= timing.ms.answer_confirm_to_playing);
        assert.ok(Number.isInteger(timing.ms.play_request_to_playing));
        writeFileSync(resolve(runtime, `voice-timing-${timing.mode}.json`), JSON.stringify(timing, null, 2) + '\n');
      } else {
        assert.equal(timing.playback_started, false);
        assert.equal(timing.ms.answer_stop_to_playing, null);
        assert.equal(timing.ms.answer_confirm_to_playing, null);
        if (speechTest?.backendUnavailable) assert.equal(timing.failed_playbacks, 1);
      }
    }
    const received = calls.slice(callCountBefore);
    if (gpu) {
      assert.equal(session.project_follow_up.source, test.input ? 'model' : 'guard');
      assert.equal(await page.getByRole('button', { name: '试听模拟音频' }).count(), 0);
      assert.deepEqual(received.map(call => call.input), test.input ? [{ text: test.input }] : []);
      if (test.upstreamDecision) {
        assert.equal(received[0].upstreamStatus, 200);
        assert.equal(received[0].engine, 'qwen-project-selector-v1');
        assert.equal(received[0].decision, test.upstreamDecision);
      }
      if (test.mode !== 'fixed' && test.input) assert.equal(session.project_follow_up.engine, received[0].engine);
    }
    return { mode: test.mode, reason: test.reason, playbackStopped, recoveredAfterReload: true, attempts: 8,
      browserMs, upstreamCalls: received.length, gpuDecisions: received.filter(call => call.engine).map(call => call.decision), speechTest };
  } finally {
    await page.close();
  }
}

async function main() {
  process.env.RETEST_FIXTURE_PORT = gpu ? '18781' : '18779';
  const proxy = gpu ? await modelTestProxy() : null;
  const speechProxy = tts ? await speechTestProxy() : null;
  const server = startWorkbench(runtime, webPort, gpu ? 18780 : 18778, '', [gpu ? '--agent-model' : '--agent-fixture']);
  let browser;
  try {
    await waitForTopics(server, origin);
    const microphone = resolve(runtime, 'fake-microphone.wav');
    if (measurePlayback) makeFakeMicrophoneWav(microphone);
    browser = await chromium.launch({ channel: 'msedge', args: measurePlayback ? [
      '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', '--use-file-for-fake-audio-capture=' + microphone,
    ] : [] });
    const results = [];
    const cases = gpu ? [
      { transcript: evidence + '。这是不应发送给模型的补充内容。', input: evidence,
        mode: 'anchored', reason: 'verification', heading: '模型证据追问', upstreamDecision: 'verification' },
      { transcript: '我们的系统用到了搜索和缓存。', input: '我们的系统用到了搜索和缓存',
        mode: 'clarify', reason: 'insufficient_evidence', heading: '证据不足，先澄清', upstreamDecision: 'clarify' },
      { transcript: evidence + '。', input: evidence, mode: 'fixed', reason: 'timeout',
        heading: '模型服务超时', proxyMode: 'timeout', upstreamDecision: 'verification' },
      { transcript: evidence + '。', input: evidence, mode: 'fixed', reason: 'unavailable',
        heading: '模型服务暂不可用', proxyMode: 'disconnect' },
      { transcript: '做过项目。', mode: 'clarify', reason: 'insufficient_evidence', heading: '证据不足，先澄清' },
    ] : [
      { transcript: evidence + '。', mode: 'anchored', reason: 'verification', heading: evidence },
      { transcript: '做过一个项目。', mode: 'clarify', reason: 'insufficient_evidence', heading: '模拟澄清' },
      { transcript: '合成回答【模拟超时】', mode: 'fixed', reason: 'timeout', heading: '模拟服务超时' },
      { transcript: '合成回答【模拟错引】', mode: 'fixed', reason: 'invalid_evidence', heading: '引用未通过校验' },
    ];
    for (const test of cases) {
      results.push(await exercise(browser, test));
    }
    writeFileSync(resolve(runtime, 'results.json'), JSON.stringify(results, null, 2) + '\n');
    console.log(`Passed ${results.length} project follow-up cases. Results at ${runtime}`);
  } finally {
    if (browser) await browser.close();
    stopWorkbench(server);
    for (const listener of [proxy, speechProxy]) {
      if (listener) {
        listener.close();
        listener.closeAllConnections();
      }
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
