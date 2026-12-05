import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(WEB_DIR, '..', '..');
const SCREENSHOTS_DIR = path.join(REPO_ROOT, 'docs', 'screenshots');
const STATE_FILE = path.join(__dirname, '.demo_feature11_state.json');

function killProc(proc) {
  if (!proc || proc.killed) return;
  if (process.platform === 'win32') {
    try { execSync(`taskkill /pid ${proc.pid} /T /F`, { stdio: 'ignore' }); } catch { /* ignore */ }
  } else {
    proc.kill('SIGTERM');
  }
}

async function waitForUrl(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch { /* retry */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function main() {
  fs.mkdirSync(SCREENSHOTS_DIR, { recursive: true });
  execSync('python scripts/demo_feature11.py --mode offline --seed-only', {
    cwd: REPO_ROOT,
    stdio: 'inherit',
  });

  if (!fs.existsSync(path.join(WEB_DIR, 'dist'))) {
    execSync('npm run build', {
      cwd: WEB_DIR,
      env: { ...process.env, VITE_API_BASE_URL: '' },
      stdio: 'inherit',
    });
  }

  const apiProc = spawn(
    'python',
    ['-m', 'uvicorn', 'e2e.offline_api:app', '--host', '127.0.0.1', '--port', '8000'],
    { cwd: WEB_DIR, env: { ...process.env, E2E_STATE_FILE: STATE_FILE }, stdio: 'ignore' }
  );
  const previewProc = spawn(
    process.platform === 'win32' ? 'npx.cmd' : 'npx',
    ['vite', 'preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'],
    { cwd: WEB_DIR, stdio: 'ignore', shell: process.platform === 'win32' }
  );

  let browser;
  try {
    await waitForUrl('http://127.0.0.1:8000/healthz');
    await waitForUrl('http://127.0.0.1:4173');

    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });

    await page.goto('http://127.0.0.1:4173/login');
    await page.getByLabel('Email').fill('reviewer@opspilot.local');
    await page.getByLabel('Password').fill('demo-password');
    await page.getByRole('button', { name: 'Sign In' }).click();
    await page.waitForURL(/\/runs$/);
    await page.locator('a[href="/runs/11111111-1111-4111-8111-111111111101"]').waitFor();
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '01-run-list.png'), fullPage: true });

    await page.goto('http://127.0.0.1:4173/runs/11111111-1111-4111-8111-111111111101?tab=review');
    await page.getByTestId('fixed-plan-summary').waitFor();
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '02-s1-review.png'), fullPage: true });

    await page.goto('http://127.0.0.1:4173/runs/11111111-1111-4111-8111-111111111102?tab=verification');
    await page.getByTestId('verification-verdict-banner').waitFor();
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '03-verified-recovery.png'), fullPage: true });

    await page.goto('http://127.0.0.1:4173/runs/11111111-1111-4111-8111-111111111103?tab=review');
    await page.getByTestId('final-resolution-banner').waitFor();
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '04-s5-false-alarm.png'), fullPage: true });

    await page.goto('http://127.0.0.1:4173/runs/11111111-1111-4111-8111-111111111104?tab=hypotheses');
    await page.getByTestId('final-resolution-banner').waitFor();
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '05-s4-escalated.png'), fullPage: true });

    console.log('[screenshots] Saved 5 screenshots under docs/screenshots/');
  } finally {
    await browser?.close();
    killProc(previewProc);
    killProc(apiProc);
  }
}

await main();
