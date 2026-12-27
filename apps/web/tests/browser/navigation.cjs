// End-to-end checks with the public topic library and a temporary, isolated database.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { createRuntime, startWorkbench, waitForTopics, stopWorkbench } = require('./workbench.cjs');

const origin = 'http://127.0.0.1:15194';
const runtime = createRuntime('navigation');

async function run() {
  process.env.RETEST_TERM_AGENT_URL = '';
  process.env.RETEST_FIXTURE_PORT = '18799';
  const server = startWorkbench(runtime, 15194, 18794, '', ['--fixture']);
  let browser;
  try {
    await waitForTopics(server, origin);
    browser = await chromium.launch({ channel: 'msedge', args: ['--mute-audio'] });
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
    page.setDefaultTimeout(9000);
    const errors = [];
    const requests = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route(/^https?:/, route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) {
        errors.push('External network request');
        return route.abort();
      }
      if (url.pathname.startsWith('/api/')) requests.push(url.pathname + url.search);
      return route.continue();
    });
    const button = name => page.getByRole('button', { name, exact: true });
    const link = name => page.getByRole('link', { name, exact: true });
    const text = label => page.getByText(label, { exact: true });
    const heading = label => page.getByRole('heading', { name: label, exact: true });
    const api = async path => {
      const response = await page.request.get(origin + '/api/' + path);
      assert.equal(response.status(), 200);
      return response.json();
    };
    const fits = async (label, widths = [1440, 1024, 768, 390, 320]) => {
      for (const width of widths) {
        await page.setViewportSize({ width, height: 900 });
        const actual = await page.evaluate(() => document.documentElement.scrollWidth);
        assert.ok(actual <= width, label + ' overflows ' + width + 'px by ' + (actual - width) + 'px');
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    };
    const score = page.getByRole('radio', { name: /部分覆盖/ });
    const editor = page.getByRole('textbox', { name: '回答内容' });
    const goToQuestion = async () => {
      await page.keyboard.press('Control+k');
      await page.getByRole('combobox').fill('softmax');
      await page.getByRole('option', { name: /softmax/ }).waitFor();
      await page.keyboard.press('Enter');
      await page.locator('.practice-question h2').filter({ hasText: 'softmax' }).waitFor();
      assert.equal(new URL(page.url()).searchParams.get('question'), 'transformer-scale');
    };

    await page.goto(origin);
    await button('开始练习').waitFor();
    await fits('home');
    await button('收起侧栏').click();
    await button('展开侧栏').click();
    await goToQuestion();
    await fits('practice');
    await editor.fill('这是一条合成回答。');
    const firstQuestion = page.getByRole('navigation', { name: '本节题目' }).getByRole('link').first();
    const dismissed = page.waitForEvent('dialog').then(dialog => {
      assert.equal(dialog.type(), 'confirm');
      return dialog.dismiss();
    });
    await firstQuestion.click();
    await dismissed;
    assert.equal(await editor.inputValue(), '这是一条合成回答。');
    assert.match(page.url(), /transformer-scale/);
    await button('保存回答与自评').click();
    await page.getByRole('alert').filter({ hasText: '请选择自评分数' }).waitFor();
    await score.check();
    await page.keyboard.press('ArrowRight');
    assert.ok(await page.getByRole('radio', { name: /回答完整/ }).isChecked());
    await page.keyboard.press('ArrowLeft');
    assert.ok(await score.isChecked());
    await button('保存回答与自评').click();
    await text('本次回答已保存').waitFor();
    assert.equal((await api('attempts')).items[0].question_id, 'transformer-scale');
    await link('查看练习记录').click();
    await page.locator('.attempt-toggle').first().click();
    await text('这是一条合成回答。').waitFor();
    await fits('expanded single answer');
    await link('重练此题').click();
    await page.locator('.practice-question h2').filter({ hasText: 'softmax' }).waitFor();
    assert.equal(await editor.inputValue(), '');
    await link('练习记录').click();
    await page.locator('.attempt-toggle').first().waitFor();
    assert.equal(await link('全部作答').getAttribute('aria-current'), 'page');
    await link('聆析首页').click();
    await page.locator('.progress-ring').click();
    await page.locator('.topic-row').first().waitFor();
    assert.equal(await button('已练习').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('.topic-row').count(), 1);
    await link('聆析首页').click();
    await page.locator('.due-row .grow-link').first().click();
    await page.locator('.practice-question h2').filter({ hasText: 'softmax' }).waitFor();
    await link('聆析首页').click();
    await page.locator('.due-row button').first().click();
    await button('撤销').click();
    await page.locator('.due-row').first().waitFor();
    await page.locator('.progress-stats a').last().click();
    await page.locator('.attempt-toggle').click();
    await button('完成复习').click();
    await text('没有待复习的题目').waitFor();
    await button('撤销').click();
    await page.locator('.attempt-toggle').waitFor();
    assert.equal((await api('dashboard')).review_count, 1);

    await link('专项练习').click();
    await page.locator('.topic-row').first().waitFor();
    await fits('library');
    await button('待加强').click();
    assert.equal(await page.locator('.topic-row').count(), 1);
    const filter = page.getByRole('textbox', { name: '搜索主题和题目' });
    await filter.fill('softmax');
    assert.doesNotMatch(page.url(), /softmax/i);
    await page.locator('.topic-row').click();
    await page.locator('.practice-question h2').filter({ hasText: 'softmax' }).waitFor();
    await page.locator('.back-link').click();
    assert.equal(await filter.inputValue(), 'softmax');
    assert.equal(await button('待加强').getAttribute('aria-pressed'), 'true');
    await link('聆析首页').click();
    await button('开始练习').click();
    await page.locator('#session-transcript').waitFor();
    await fits('session');
    const sessionUrl = page.url();
    assert.equal((await api('dashboard')).active_session.question_count, 3);
    await editor.fill('未保存的合成内容');
    const discard = page.waitForEvent('dialog').then(dialog => dialog.accept());
    await button('退出').click();
    await discard;
    await link('继续模拟').click();
    await page.locator('#session-transcript').waitFor();
    assert.equal(page.url(), sessionUrl);
    assert.equal(await editor.inputValue(), '');

    for (let i = 1; i <= 3; i++) {
      await editor.fill('合成测试第' + i + '题');
      await score.check();
      await button('回答完毕，保存记录').click();
      await text('本题已保存。').waitFor();
      if (i === 1) {
        await button('退出').click();
        await link('模拟面试').click();
        await link('继续作答').click();
        await text('合成测试第1题').waitFor();
        assert.equal(page.url(), sessionUrl);
      }
      await button(i < 3 ? '进入下一题' : '完成并查看复盘').click();
    }
    const index = page.getByRole('navigation', { name: '逐题记录' });
    await index.getByRole('button').last().click();
    await text('合成测试第3题').waitFor();
    await fits('session report');
    await link('聆析首页').click();
    await page.locator('.progress-stats a').nth(1).click();
    await link('查看复盘').waitFor();
    assert.equal(await button('已完成').getAttribute('aria-pressed'), 'true');
    await fits('session history');
    assert.equal((await api('dashboard')).completed_sessions, 1);

    // More than the six-row dashboard preview and more than one history page.
    for (let i = 0; i < 12; i++) {
      const created = await page.request.post(origin + '/api/practice/attempts', { data: {
        topic_id: 'transformer', question_id: 'transformer-main', manual_transcript: '示例 ' + i, self_score: 1,
      } });
      assert.equal(created.status(), 201);
    }
    await link('单题练习').click();
    await button('下一页').click();
    await page.locator('.attempt-toggle').first().click();
    await text('这是一条合成回答。').waitFor();
    assert.equal(await page.locator('.attempt-toggle').count(), 1);
    await link('待复习').click();
    await button('下一页').waitFor();
    assert.equal((await api('attempts?scope=review')).total, 16);
    await link('全部作答').click();
    await button('下一页').click();
    await page.locator('.attempt-toggle').first().click();
    await link('查看本场').click();
    await text('合成测试第3题').waitFor();
    assert.equal(await index.locator('button[aria-current=step] .review-number').innerText(), '3');

    await page.setViewportSize({ width: 390, height: 844 });
    await button('语音工具').click();
    const tools = page.getByRole('dialog', { name: '语音工具' });
    await tools.getByRole('link', { name: '噪声检测', exact: true }).click();
    await heading('噪声检测').waitFor();
    await tools.waitFor({ state: 'hidden' });
    assert.equal(await page.title(), '噪声检测 · 聆析');
    await button('语音工具').click();
    await page.keyboard.press('Escape');
    await tools.waitFor({ state: 'hidden' });
    await link('专项练习').click();
    await page.locator('.topic-row').nth(1).click();
    await page.getByRole('combobox', { name: '切换题目' }).selectOption('transformer-scale');
    await page.locator('.practice-question h2').filter({ hasText: 'softmax' }).waitFor();
    await button('搜索题目和功能').click();
    const finder = page.getByRole('dialog', { name: '快速搜索' });
    await finder.getByRole('combobox').fill('模型状态');
    await finder.getByRole('option', { name: '模型状态' }).click();
    await page.locator('.model-table-wrap').waitFor();
    await fits('model status');
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
    assert.ok(!requests.some(url => /softmax|\/audio$|asr\/draft/i.test(url)), 'Search terms or unrequested media');
    assert.deepEqual(errors, []);
    console.log('PASS navigation, single-question history, draft protection, resume, review, pagination and responsive layouts');
  } finally {
    try { if (browser) await browser.close(); } finally { stopWorkbench(server); }
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
