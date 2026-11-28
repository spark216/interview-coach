const { spawn, spawnSync } = require('node:child_process');
const { mkdirSync, mkdtempSync, writeFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');

const project = resolve(__dirname, '../../../..');
const output = resolve(project, '.runtime/browser-tests');

function createRuntime(prefix) {
  mkdirSync(output, { recursive: true });
  return mkdtempSync(resolve(output, `${prefix}-`));
}

function startWorkbench(runtime, webPort, apiPort, asrUrl = '', flags = []) {
  return spawn(process.execPath, ['apps/web/scripts/dev.mjs', ...flags], {
    cwd: project,
    env: {
      ...process.env, RETEST_ASR_URL: asrUrl, RETEST_CONTENT_PROFILE: 'demo',
      INTERVIEW_RUNTIME_DIR: runtime, PORT: String(webPort), RETEST_API_PORT: String(apiPort),
    },
    stdio: 'inherit',
    windowsHide: true,
  });
}

async function waitForTopics(server, origin) {
  for (let attempt = 0; attempt < 80; attempt++) {
    if (server.exitCode !== null) throw new Error(`Workbench exited with code ${server.exitCode}`);
    try {
      if ((await fetch(`${origin}/api/topics`, { signal: AbortSignal.timeout(1000) })).ok) return;
    } catch {}
    await delay(250);
  }
  throw new Error(`Workbench API failed to start at ${origin}`);
}

function stopWorkbench(server) {
  if (!server.pid || server.exitCode !== null) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill.exe', ['/PID', String(server.pid), '/T', '/F'], { windowsHide: true });
  } else {
    server.kill('SIGTERM');
  }
}

function makeFakeMicrophoneWav(path) {
  const sampleRate = 16000;
  const samples = sampleRate * 2;
  const wav = Buffer.alloc(44 + samples * 2);
  wav.write('RIFF', 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(sampleRate, 24);
  wav.writeUInt32LE(sampleRate * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36);
  wav.writeUInt32LE(samples * 2, 40);
  for (let index = 0; index < samples; index++) {
    const sample = Math.round(Math.sin(2 * Math.PI * 440 * index / sampleRate) * 4000);
    wav.writeInt16LE(sample, 44 + index * 2);
  }
  writeFileSync(path, wav);
}

module.exports = { createRuntime, startWorkbench, waitForTopics, stopWorkbench, makeFakeMicrophoneWav };
