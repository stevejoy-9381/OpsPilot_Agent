import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_DIR = path.resolve(__dirname, '..');
const STATE_FILE = path.join(__dirname, '.e2e_state.json');

let apiProc = null;
let previewProc = null;
let controlServer = null;

function killProc(proc) {
  if (!proc || proc.killed) return;
  if (process.platform === 'win32') {
    try { execSync(`taskkill /pid ${proc.pid} /T /F`, { stdio: 'ignore' }); } catch { /* already dead */ }
  } else {
    proc.kill('SIGTERM');
  }
}

function startApi() {
  const proc = spawn(
    'python',
    ['-m', 'uvicorn', 'e2e.offline_api:app', '--host', '127.0.0.1', '--port', '8000'],
    {
      cwd: WEB_DIR,
      env: { ...process.env, E2E_STATE_FILE: STATE_FILE },
      stdio: ['ignore', 'pipe', 'pipe'],
    }
  );
  proc.stdout.on('data', (chunk) => process.stdout.write(`[api] ${chunk}`));
  proc.stderr.on('data', (chunk) => process.stderr.write(`[api] ${chunk}`));
  return proc;
}

async function waitForUrl(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function main() {
  if (fs.existsSync(STATE_FILE)) fs.unlinkSync(STATE_FILE);

  console.log('[e2e] Building production bundle (API proxied through vite preview)...');
  execSync('npm run build', {
    cwd: WEB_DIR,
    env: { ...process.env, VITE_API_BASE_URL: '' },
    stdio: 'inherit',
  });

  apiProc = startApi();
  await waitForUrl('http://127.0.0.1:8000/healthz');
  console.log('[e2e] Offline API ready on http://127.0.0.1:8000');

  previewProc = spawn(
    process.platform === 'win32' ? 'npx.cmd' : 'npx',
    ['vite', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'],
    { cwd: WEB_DIR, stdio: 'pipe', shell: process.platform === 'win32' }
  );
  await waitForUrl('http://127.0.0.1:4173');
  console.log('[e2e] Vite preview ready on http://127.0.0.1:4173');

  // Local control server so test (f) can kill & restart the API process
  controlServer = http.createServer(async (req, res) => {
    if (req.method === 'POST' && req.url === '/restart-api') {
      if (apiProc) {
        killProc(apiProc);
        await new Promise((r) => setTimeout(r, 800));
      }
      apiProc = startApi();
      await waitForUrl('http://127.0.0.1:8000/healthz');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ restarted: true }));
      return;
    }
    res.writeHead(404);
    res.end();
  });
  await new Promise((resolve) => controlServer.listen(4174, '127.0.0.1', resolve));

  const start = Date.now();
  const pw = spawn(
    process.platform === 'win32' ? 'npx.cmd' : 'npx',
    ['playwright', 'test'],
    { cwd: WEB_DIR, stdio: 'inherit', shell: process.platform === 'win32' }
  );

  const exitCode = await new Promise((resolve) => pw.on('exit', resolve));
  const elapsedSec = ((Date.now() - start) / 1000).toFixed(2);
  console.log(`[e2e] Total Playwright duration: ${elapsedSec}s (exit ${exitCode})`);
  process.exitCode = exitCode ?? 1;
}

try {
  await main();
} finally {
  controlServer?.close();
  killProc(apiProc);
  killProc(previewProc);
  if (fs.existsSync(STATE_FILE)) fs.unlinkSync(STATE_FILE);
}
