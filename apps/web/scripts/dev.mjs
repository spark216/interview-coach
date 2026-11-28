import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(scriptDir, '..');
const projectRoot = resolve(webRoot, '../..');
const { values } = parseArgs({ options: {
  fixture: { type: 'boolean' },
  'agent-fixture': { type: 'boolean' },
  'agent-model': { type: 'boolean' },
  'local-asr': { type: 'boolean' },
  'api-only': { type: 'boolean' },
} });
const agentFixture = values['agent-fixture'];
const agentModel = values['agent-model'];
const fixture = values.fixture || agentFixture || agentModel;
const localAsr = values['local-asr'];
if (fixture && localAsr) throw new Error('Choose either --fixture or --local-asr.');
if (agentFixture && agentModel) throw new Error('Choose one Agent experiment mode.');
if (agentModel && !(process.env.RETEST_LLM_URL && process.env.RETEST_LLM_TOKEN)) {
  throw new Error('Provide RETEST_LLM_URL and RETEST_LLM_TOKEN for the GPU experiment.');
}
const localAsrPort = Number(process.env.RETEST_LOCAL_ASR_PORT || '8769');
const fixturePort = Number(process.env.RETEST_FIXTURE_PORT || '8768');
const runtimeDir = resolve(projectRoot, process.env.INTERVIEW_RUNTIME_DIR
  || (agentModel ? '.runtime/retest_agent_model' : agentFixture ? '.runtime/retest_agent_fixture'
    : fixture ? '.runtime/retest_fixture' : '.runtime/retest_mvp'));
const tokenPath = resolve(runtimeDir, 'api-token');

mkdirSync(runtimeDir, { recursive: true });
let token = process.env.INTERVIEW_API_TOKEN || (existsSync(tokenPath) ? readFileSync(tokenPath, 'utf8').trim() : '');
if (!token) {
  token = randomBytes(32).toString('base64url');
  writeFileSync(tokenPath, token, { encoding: 'utf8', flag: 'wx' });
}

const env = {
  ...process.env,
  INTERVIEW_RUNTIME_DIR: runtimeDir,
  INTERVIEW_API_TOKEN: token,
  RETEST_ASR_URL: fixture ? `http://127.0.0.1:${fixturePort}`
    : localAsr ? `http://127.0.0.1:${localAsrPort}`
    : (process.env.RETEST_ASR_URL ?? (values['api-only'] ? '' : 'http://127.0.0.1:8766')),
};
if (fixture) env.RETEST_CONTENT_PROFILE = 'demo';
env.RETEST_AGENT_FIXTURE = agentFixture ? '1' : '0';
env.RETEST_AGENT_MODEL_EXPERIMENT = agentModel ? '1' : '0';
const webPort = Number(process.env.PORT || '5173');
const apiPort = Number(process.env.RETEST_API_PORT || '8767');
const embeddedPython = resolve(projectRoot, '.tools/python311/python.exe');
const python = process.env.INTERVIEW_PYTHON || (existsSync(embeddedPython)
  ? embeddedPython
  : (process.platform === 'win32' ? 'python' : 'python3'));
const apiEntry = resolve(projectRoot, 'services/api/run.py');
const viteEntry = resolve(webRoot, 'node_modules/vite/bin/vite.js');
const children = [];
let stopping = false;

function start(command, args, cwd, label) {
  const child = spawn(command, args, { cwd, env, stdio: 'inherit', windowsHide: true });
  child.on('error', (error) => {
    console.error(`[${label}] 启动失败：${error.message}${label === 'API' ? '。请检查 INTERVIEW_PYTHON 配置和依赖安装。' : ''}`);
    stop(1);
  });
  child.on('exit', (code, signal) => {
    if (!stopping) {
      console.error(`[${label}] 已退出（${signal || (code ?? 0)}），正在关闭另一项服务。`);
      stop(code || 1);
    }
  });
  children.push(child);
}

function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  for (const child of children) child.kill('SIGTERM');
  const force = setTimeout(() => {
    for (const child of children) child.kill('SIGKILL');
    process.exit(code);
  }, 3000);
  force.unref();
  if (!children.length) process.exit(code);
}

process.on('SIGINT', () => stop(0));
process.on('SIGTERM', () => stop(0));

if (fixture) {
  console.log('ASR fixture 模式：合成题库，固定转写输出，仅用于接口联调。');
  start(python, ['-I', resolve(projectRoot, 'scripts/asr_fixture_service.py'), '--port', String(fixturePort),
    '--runtime-dir', resolve(runtimeDir, 'fixture')], projectRoot, 'ASR FIXTURE');
}
if (agentFixture) console.log('Agent fixture：模拟证据追问和试听音，不加载语言或语音模型。');
if (agentModel) console.log('Agent GPU 实验：只使用合成回答，通过回环地址调用已授权的模型服务。');
if (localAsr) {
  start(python, ['-I', '-B', resolve(projectRoot, 'scripts/asr_whisper_service.py'), '--port', String(localAsrPort),
    '--runtime-dir', resolve(runtimeDir, 'local_asr')], projectRoot, 'ASR CPU');
}
start(python, ['-I', apiEntry, '--port', String(apiPort)], projectRoot, 'API');
if (!values['api-only']) {
  start(process.execPath, [viteEntry, '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'], webRoot, 'WEB');
  console.log(`复试工作台：http://127.0.0.1:${webPort}（API 127.0.0.1:${apiPort}）`);
}
