import { expect, test } from '@playwright/test';

const API = 'http://127.0.0.1:8000';
const CONTROL = 'http://127.0.0.1:4174';

const S1_RUN = '11111111-1111-4111-8111-111111111111';
const REJECT_RUN = '11111111-1111-4111-8111-111111111112';
const STALE_RUN = '11111111-1111-4111-8111-111111111113';
const EXPIRED_RUN = '11111111-1111-4111-8111-111111111114';
const DUP_RUN = '11111111-1111-4111-8111-111111111115';
const S5_RUN = '11111111-1111-4111-8111-111111111116';
const S3_RUN = '11111111-1111-4111-8111-111111111117';
const SSE_RUN = '11111111-1111-4111-8111-111111111118';

async function loginAs(page: import('@playwright/test').Page, email: string) {
  await page.goto('/login');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill('demo-password');
  await page.getByRole('button', { name: 'Sign In' }).click();
  await expect(page).toHaveURL(/\/runs$/);
}

test.beforeEach(async ({ request }) => {
  await request.post(`${API}/e2e/reset`);
});

test('(a) S1 happy path + hostile data stays inert end-to-end', async ({ page, request }) => {
  await loginAs(page, 'reviewer@opspilot.local');

  await page.locator(`a[href="/runs/${S1_RUN}"]`).click();
  await expect(page).toHaveURL(new RegExp(`/runs/${S1_RUN}`));

  // Hostile model_note is rendered inertly
  await expect(page.getByTestId('fixed-plan-summary')).toContainText(
    'Roll back orders from v1.3.0 to v1.2.0'
  );
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();

  // Check Evidence Viewer hostile log payload
  await page.getByRole('link', { name: 'Open in Viewer' }).first().click();
  await expect(page.getByTestId('instruction-warning-chip')).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();

  await page.getByRole('link', { name: /Back to Run/i }).click();
  await page.getByRole('tab', { name: 'Review' }).click();

  await page.getByRole('button', { name: 'Approve Plan' }).click();
  await page.getByRole('button', { name: 'Confirm Approve' }).click();
  await expect(
    page.getByText(/Approved\. Waiting for the broker to execute/i)
  ).toBeVisible();

  // Scripted broker + verifier completion
  await request.post(`${API}/e2e/runs/${S1_RUN}/complete-s1`);
  await page.getByRole('link', { name: /View Execution & Verification/i }).click();
  await page.reload();
  await page.getByRole('tab', { name: 'Verification' }).click();
  await expect(page.getByTestId('final-resolution-banner')).toContainText(
    'Verified Recovery'
  );
  await expect(page.getByTestId('verification-verdict-banner')).toContainText(
    'Verdict: RECOVERED'
  );
});

test('(b) Reject path transitions run to escalated (reviewer_rejected)', async ({ page }) => {
  await loginAs(page, 'reviewer@opspilot.local');
  await page.goto(`/runs/${REJECT_RUN}?tab=review`);

  await page.getByLabel(/Reason/i).fill('Target still degraded');
  await page.getByRole('button', { name: /Reject & Escalate/i }).click();
  await page.getByRole('button', { name: 'Confirm Reject' }).click();

  await expect(
    page.getByText(/Rejected — run transitioned to escalated/i)
  ).toBeVisible();
});

test('(c) Stale target refusal shows 409 stale_target', async ({ page }) => {
  await loginAs(page, 'reviewer@opspilot.local');
  await page.goto(`/runs/${STALE_RUN}?tab=review`);

  await page.getByRole('button', { name: 'Approve Plan' }).click();
  await page.getByRole('button', { name: 'Confirm Approve' }).click();
  await expect(
    page.getByText(/Target version changed from v1\.3\.0 to v1\.4\.0/i)
  ).toBeVisible();
});

test('(d) Expired plan disables controls locally ("Expired (the server decides)")', async ({ page }) => {
  await loginAs(page, 'reviewer@opspilot.local');
  await page.goto(`/runs/${EXPIRED_RUN}?tab=review`);

  await expect(
    page.getByTestId('plan-countdown').getByText('Expired (the server decides)')
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve Plan' })).toBeDisabled();
});

test('(e) Duplicate tab approval results in AlreadyDecided in second tab', async ({ browser }) => {
  const ctx = await browser.newContext();
  const page1 = await ctx.newPage();
  const page2 = await ctx.newPage();

  await loginAs(page1, 'reviewer@opspilot.local');
  await page1.goto(`/runs/${DUP_RUN}?tab=review`);
  await page2.goto(`/runs/${DUP_RUN}?tab=review`);

  await page1.getByRole('button', { name: 'Approve Plan' }).click();
  await page1.getByRole('button', { name: 'Confirm Approve' }).click();
  await expect(
    page1.getByText(/Approved\. Waiting for the broker to execute/i)
  ).toBeVisible();

  await page2.getByRole('button', { name: 'Approve Plan' }).click();
  await page2.getByRole('button', { name: 'Confirm Approve' }).click();
  await expect(
    page2.getByText(/A decision has already been recorded/i)
  ).toBeVisible();

  await ctx.close();
});

test('(f) API process killed and restarted during run: UI reconnects without gaps or duplicates', async ({ page, request }) => {
  await loginAs(page, 'reviewer@opspilot.local');
  await page.goto(`/runs/${SSE_RUN}?tab=timeline`);

  await expect(page.getByText('Run Created')).toBeVisible();

  // Kill and restart API process; emit seq=2 after restart
  const restartRes = await request.post(`${CONTROL}/restart-api`);
  expect(restartRes.ok()).toBe(true);
  await request.post(`${API}/e2e/runs/${SSE_RUN}/emit-event/2`);

  await expect(page.getByText('Tool Dispatched')).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText('Run Created')).toHaveCount(1);
});

test('(g) Viewer account has no decision controls and direct API POST returns 403', async ({ page }) => {
  await loginAs(page, 'viewer@opspilot.local');
  await page.goto(`/runs/${S1_RUN}?tab=review`);

  await expect(page.getByTestId('fixed-plan-summary')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve Plan' })).toHaveCount(0);

  // Direct API call from browser (goes through same-origin proxy)
  const directStatus = await page.evaluate(async () => {
    const res = await fetch(
      `/plans/22222222-2222-4222-8222-222222222221/decisions`,
      {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'OpsPilotApp',
          'If-Match': '3',
          'Idempotency-Key': 'viewer-attempt-1',
        },
        body: JSON.stringify({
          decision: 'approve',
          submitted_plan_hash: 'a'.repeat(64),
          reason: '',
        }),
      }
    );
    return res.status;
  });
  expect(directStatus).toBe(403);
});

test('(h) S5 false_alarm_closed and S3 escalated/unknown display', async ({ page }) => {
  await loginAs(page, 'reviewer@opspilot.local');

  await page.goto(`/runs/${S5_RUN}?tab=review`);
  await expect(page.getByTestId('final-resolution-banner')).toContainText(
    'Closed automatically as a false alarm'
  );

  await page.goto(`/runs/${S3_RUN}?tab=hypotheses`);
  await expect(
    page.getByText(/Outcome: UNKNOWN — insufficient_evidence/i)
  ).toBeVisible();
});
