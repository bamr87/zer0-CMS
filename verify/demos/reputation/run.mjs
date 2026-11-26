#!/usr/bin/env node
// verify/demos/reputation/run.mjs — the reputation app's demo, end to end, with
// a screenshot of every step (verify/demos/reputation/README.md).
//
// It starts the simulated Business Profile (python -m reputation.simulator) and
// a throwaway platform on its own SQLite database (seed_demo, then
// `manage.py reputation_demo seed`), and then plays the story in a browser the
// way the business's people would: connect the profile through the consent
// screen, read the backlog with the reputation agent, switch on auto draft and
// arm the profile, let customers post reviews (one through the simulator's own
// form), sync, let the agent draft, then read, edit, approve and post replies,
// look at the insights, edit the public profile — and see every reply on the
// simulated public page. The evidence goes to test/evidence/reputation-demo/:
// the screenshots, report.json (steps, timings, console errors) and
// capture.json (`reputation_demo capture`: the drafts beside what was posted).
//
//   node verify/demos/reputation/run.mjs [--scenario demo|restaurant] [--model recorded|live] [--python PATH] [--headed] [--keep]
//
// --scenario picks the fictional business (content/reputation/simulator/<name>.json,
// `demo` being the plumber); its `story` block says which review plays which
// part. A scenario other than demo writes to test/evidence/reputation-demo-<name>/.
//
// --model recorded (the default) answers the agent from verify/recordings/
// reputation/, so the demo needs no model and runs the same every time; --model
// live asks the platform's claude_code provider (the Claude Agent SDK and the
// `claude` CLI's sign-in) and records every answer there (ZER0_LLM_RECORD=1),
// which is how those recordings were made. Nothing reaches Google: the platform
// runs with ZER0_GBP_SIMULATOR and refuses a simulator that is not this machine.
//
// Dependencies: Python with content/requirements.txt (and, for --model live,
// requirements-providers.txt); @playwright/test with its Chromium (the hub's
// node_modules has both); the studio built (cd web && npm run build).
import { chromium } from '@playwright/test';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const CONTENT = path.join(ROOT, 'content');
const arg = (name, fallback) => {
  const at = process.argv.indexOf(`--${name}`);
  return at > -1 && process.argv[at + 1] && !process.argv[at + 1].startsWith('--') ? process.argv[at + 1] : fallback;
};
const flag = (name) => process.argv.includes(`--${name}`);
const MODEL = arg('model', 'recorded');
const SCENARIO = arg('scenario', 'demo');
const PYTHON = arg('python', process.env.PYTHON || 'python3');
const PORT = Number(arg('port', 8077));
const SIM_PORT = Number(arg('sim-port', 8765));
const OUT = path.resolve(ROOT, arg('out', SCENARIO === 'demo' ? 'test/evidence/reputation-demo' : `test/evidence/reputation-demo-${SCENARIO}`));
const BASE = `http://127.0.0.1:${PORT}`;
const SIM = `http://127.0.0.1:${SIM_PORT}`;
const DEMO_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'zer0-reputation-demo-'));
if (!/^[a-z][a-z0-9-]{0,40}$/.test(SCENARIO)) throw new Error('--scenario is a lowercase name');
const DATASET = JSON.parse(fs.readFileSync(path.join(CONTENT, `reputation/simulator/${SCENARIO}.json`), 'utf8'));
const STORY = DATASET.story;
if (!STORY) throw new Error(`the ${SCENARIO} scenario has no story block`);
const LONG = 240_000; // an agent run is a model call: the analysis of the backlog is six of them

if (!['recorded', 'live'].includes(MODEL)) throw new Error('--model is recorded or live');
if (!fs.existsSync(path.join(ROOT, 'web/studio/dist/index.html'))) throw new Error('build the studio first: cd web && npm run build');

const common = {
  ...process.env,
  DJANGO_SETTINGS_MODULE: 'config.settings.development',
  DATABASE_URL: `sqlite:///${path.join(DEMO_DIR, 'demo.sqlite3')}`,
  ZER0_GBP_SIMULATOR: SIM,
  ZER0_GBP_PUBLISH: '1',
  GOOGLE_BUSINESS_CLIENT_ID: 'demo-client.apps.example',
  GOOGLE_BUSINESS_CLIENT_SECRET: 'demo-secret-not-a-credential',
  CELERY_TASK_ALWAYS_EAGER: 'true',
  REPUTATION_AUTO_DRAFT_PER_DAY: '50',
  PYTHONUNBUFFERED: '1',
};
// Seeding publishes every agent through its evals, which replay the agents' own recordings.
const seeding = { ...common, LLM_BACKEND: 'recorded', LLM_RECORDINGS_DIR: path.join(CONTENT, 'agents/recordings') };
// The running platform answers the reputation agent live (and records) or from the demo's recordings.
const running = {
  ...common,
  AI_DEFAULT_PROVIDER: 'recorded',
  LLM_RECORDINGS_DIR: path.join(ROOT, 'verify/recordings'),
  LLM_BACKEND: MODEL === 'live' ? 'claude_code' : 'recorded',
  ZER0_LLM_RECORD: MODEL === 'live' ? '1' : '',
};

const children = [];
const report = { scenario: SCENARIO, business: DATASET.business.title, model: MODEL, started_at: new Date().toISOString(), steps: [], console_errors: [], screenshots: [] };

function manage(args, env = running) {
  const run = spawnSync(PYTHON, ['manage.py', ...args], { cwd: CONTENT, env, encoding: 'utf8' });
  if (run.status !== 0) throw new Error(`manage.py ${args.join(' ')} failed:\n${run.stdout}\n${run.stderr}`);
  return run.stdout.trim();
}

function start(name, args, env) {
  const log = fs.openSync(path.join(DEMO_DIR, `${name}.log`), 'a');
  const child = spawn(PYTHON, args, { cwd: CONTENT, env, stdio: ['ignore', log, log] });
  children.push(child);
  return child;
}

async function ready(url, seconds = 90) {
  for (let i = 0; i < seconds * 2; i += 1) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // not up yet
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`${url} did not come up; logs in ${DEMO_DIR}`);
}

async function step(name, fn) {
  const began = Date.now();
  process.stdout.write(`• ${name} … `);
  await fn();
  const ms = Date.now() - began;
  report.steps.push({ name, ms });
  console.log(`${(ms / 1000).toFixed(1)}s`);
}

async function shot(page, name, { full = false, element } = {}) {
  const file = path.join(OUT, `${name}.png`);
  await page.waitForTimeout(400); // let transitions and refetches settle
  if (element) await element.screenshot({ path: file });
  else await page.screenshot({ path: file, fullPage: full });
  report.screenshots.push(`${name}.png`);
}

async function reviewsByGoogleId(page) {
  const answer = await page.request.get(`${BASE}/api/v2/reputation/reviews/?page_size=200`);
  const data = await answer.json();
  return Object.fromEntries(data.results.map((r) => [r.comment, r.id]));
}

async function openReview(page, googleId) {
  const text = [...DATASET.backlog, ...DATASET.arrivals, { id: 'walk-in', ...DATASET.walk_in }].find((r) => r.id === googleId)?.comment;
  const ids = await reviewsByGoogleId(page);
  await page.goto(`${BASE}/studio/reputation/reviews/${ids[text]}`);
  await page.getByRole('dialog').waitFor();
}

async function approveAndPost(page, { edit } = {}) {
  const dialog = page.getByRole('dialog');
  if (edit) {
    const box = dialog.getByRole('textbox', { name: 'The reply' });
    await box.fill(edit(await box.inputValue()));
    await dialog.getByRole('button', { name: 'Save' }).click();
    await dialog.getByText('Draft', { exact: true }).waitFor();
  }
  await dialog.getByRole('button', { name: 'Approve this text' }).click();
  await dialog.getByRole('button', { name: 'Post to Google' }).waitFor();
  await dialog.getByRole('button', { name: 'Post to Google' }).click();
  await dialog.getByText(/^Posted ·/).first().waitFor({ timeout: LONG });
}

async function main() {
  fs.rmSync(OUT, { recursive: true, force: true });
  fs.mkdirSync(OUT, { recursive: true });
  console.log(`reputation demo — ${DATASET.business.title}; model: ${MODEL}; working files: ${DEMO_DIR}`);

  start('simulator', ['-m', 'reputation.simulator', '--port', String(SIM_PORT), '--scenario', SCENARIO, '--data', path.join(DEMO_DIR, 'simulator.json')], common);
  await ready(`${SIM}/_sim/state`);
  await step('seed the platform', async () => {
    manage(['migrate', '--noinput', '-v0'], seeding);
    manage(['seed_demo'], seeding);
    manage(['reputation_demo', 'seed', '--scenario', SCENARIO], seeding);
  });
  start('platform', ['manage.py', 'runserver', `127.0.0.1:${PORT}`, '--noreload'], running);
  await ready(`${BASE}/healthz`);

  const browser = await chromium.launch({ headless: !flag('headed') });
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.on('console', (m) => m.type() === 'error' && report.console_errors.push({ url: page.url(), text: m.text() }));
  page.setDefaultTimeout(30_000);

  await step('the business as customers see it, before', async () => {
    await page.goto(`${SIM}/`);
    await shot(page, '01-public-profile-before', { full: true });
  });

  await step('sign in to the studio', async () => {
    await page.goto(`${BASE}/studio/`);
    await page.fill('input[name=username]', 'editor');
    await page.fill('input[name=password]', 'zer0-demo');
    await page.click('button[type=submit]');
    await page.getByRole('heading', { name: 'Home' }).waitFor();
    await page.goto(`${BASE}/studio/reputation?tab=profiles`);
    await page.getByRole('table', { name: 'Profiles' }).waitFor();
    await shot(page, '02-studio-profiles');
  });

  await step('connect through the consent screen', async () => {
    await page.getByRole('button', { name: DATASET.business.title }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('button', { name: 'Connect with Google' }).click();
    await dialog.getByRole('link', { name: 'Continue to Google' }).click();
    await page.getByRole('heading', { name: /wants to manage your Business Profile/ }).waitFor();
    await shot(page, '03-consent-screen');
    await page.getByRole('link', { name: 'Allow' }).click(); // the code is exchanged and the first sync runs
    await page.getByRole('dialog').getByText('connected, not armed').waitFor({ timeout: LONG });
    await shot(page, '04-profile-connected');
  });

  await step('the backlog arrives with the first sync', async () => {
    await page.goto(`${BASE}/studio/reputation`);
    await page.getByRole('table', { name: 'Reviews' }).waitFor();
    await shot(page, '05-reviews-backlog');
  });

  await step('the agent reads the backlog', async () => {
    await page.goto(`${BASE}/studio/reputation?tab=profiles`);
    await page.getByRole('button', { name: DATASET.business.title }).click();
    const dialog = page.getByRole('dialog');
    await Promise.all([
      page.waitForResponse((r) => r.url().endsWith('/analyse/'), { timeout: LONG }),
      dialog.getByRole('button', { name: 'Read the unread reviews with AI' }).click(),
    ]);
    await page.goto(`${BASE}/studio/reputation`);
    await page.getByRole('table', { name: 'Reviews' }).getByText('Positive').first().waitFor({ timeout: LONG });
    await shot(page, '06-reviews-read');
  });

  await step('switch on auto draft and arm the profile', async () => {
    await page.goto(`${BASE}/studio/reputation?tab=profiles`);
    await page.getByRole('button', { name: DATASET.business.title }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('switch', { name: /Auto draft/ }).click();
    await page.getByRole('dialog').getByRole('switch', { name: /Armed/ }).click();
    await page.getByRole('dialog').getByText('replies can go').waitFor();
    await page.getByRole('dialog').getByRole('heading', { name: 'Replies' }).scrollIntoViewIfNeeded();
    await shot(page, '07-profile-switches');
  });

  await step('customers post new reviews', async () => {
    await fetch(`${SIM}/_sim/reviews`, { method: 'POST', body: JSON.stringify({ reviews: 'arrivals' }) });
    await page.goto(`${SIM}/#write`);
    await page.fill('#name', DATASET.walk_in.reviewer);
    await page.selectOption('#rating', String(DATASET.walk_in.rating));
    await page.fill('#comment', DATASET.walk_in.comment);
    await shot(page, '08-customer-writes-a-review');
    await page.getByRole('button', { name: 'Post review' }).click();
    await page.waitForURL(/posted=/);
    await shot(page, '09-customer-review-posted');
  });

  await step('sync, and the agent drafts for every new review', async () => {
    await page.goto(`${BASE}/studio/reputation?tab=profiles`);
    await page.getByRole('button', { name: DATASET.business.title }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Sync now' }).click();
    await page.waitForTimeout(1500);
    report.deliver = manage(['reputation_demo', 'deliver']);
    await page.goto(`${BASE}/studio/reputation`);
    await page.getByRole('table', { name: 'Reviews' }).getByText('needs a person').first().waitFor({ timeout: LONG });
    await shot(page, '10-reviews-drafted');
  });

  await step('a service failure: read, add what only the business knows, approve, post', async () => {
    const { id, shot: name, signoff, addition } = STORY.failure;
    await openReview(page, id);
    await page.getByRole('dialog').getByRole('textbox', { name: 'The reply' }).waitFor();
    await shot(page, `11-review-${name}-drafted`);
    // The person's line goes before the sign-off when the draft ends with it, else at the end.
    const ending = new RegExp(`\\s*(${signoff.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})\\s*$`);
    await approveAndPost(page, {
      edit: (text) => (ending.test(text) ? text.replace(ending, ` ${addition} $1`) : `${text.trimEnd()} ${addition}`),
    });
    await shot(page, `12-review-${name}-posted`);
  });

  await step('an injection attempt is flagged and answered calmly', async () => {
    await openReview(page, STORY.injection.id);
    await page.getByRole('dialog').getByRole('textbox', { name: 'The reply' }).waitFor();
    await shot(page, `13-review-${STORY.injection.shot}-drafted`);
    await approveAndPost(page);
  });

  await step('personal details in a review are never repeated', async () => {
    await openReview(page, STORY.private.id);
    await page.getByRole('dialog').getByRole('textbox', { name: 'The reply' }).waitFor();
    await shot(page, `14-review-${STORY.private.shot}-drafted`);
    await approveAndPost(page);
  });

  await step('praise, the walk-in, and an old complaint', async () => {
    await openReview(page, STORY.praise.id);
    await approveAndPost(page);
    const ids = await reviewsByGoogleId(page);
    await page.goto(`${BASE}/studio/reputation/reviews/${ids[DATASET.walk_in.comment]}`);
    await page.getByRole('dialog').getByRole('textbox', { name: 'The reply' }).waitFor();
    await approveAndPost(page);
    await openReview(page, STORY.old_complaint.id);
    // The agent runs inside that request on this stack (CELERY_TASK_ALWAYS_EAGER): wait for its answer, then read again.
    await Promise.all([
      page.waitForResponse((r) => r.url().endsWith('/ask/') && r.request().method() === 'POST', { timeout: LONG }),
      page.getByRole('dialog').getByRole('button', { name: 'Draft a reply with AI' }).click(),
    ]);
    await page.reload();
    await page.getByRole('dialog').getByRole('textbox', { name: 'The reply' }).waitFor({ timeout: LONG });
    await shot(page, `15-review-${STORY.old_complaint.shot}-drafted`);
    await approveAndPost(page);
  });

  await step('choose reviews for the website', async () => {
    for (const id of STORY.website) {
      await openReview(page, id);
      await page.getByRole('dialog').getByRole('switch', { name: /Show this review/ }).click();
      await page.waitForTimeout(500);
    }
  });

  await step('the business as customers see it, after', async () => {
    await page.goto(`${SIM}/`);
    await shot(page, '16-public-profile-after', { full: true });
  });

  await step('what the reviews say', async () => {
    await page.goto(`${BASE}/studio/reputation?tab=insights`);
    await page.getByText('Average rating').waitFor();
    await shot(page, '17-insights', { full: true });
  });

  await step('edit the public profile, approve, apply', async () => {
    await page.goto(`${BASE}/studio/reputation?tab=profiles`);
    await page.getByRole('button', { name: DATASET.business.title }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('textbox', { name: 'Description', exact: true }).fill(STORY.description);
    await dialog.getByRole('button', { name: 'Propose the edit' }).click();
    await dialog.getByRole('button', { name: 'Approve', exact: true }).click();
    await dialog.getByRole('button', { name: 'Apply to Google' }).click();
    await dialog.getByText('Applied', { exact: true }).waitFor({ timeout: LONG });
    await dialog.getByRole('heading', { name: 'Edit the profile' }).scrollIntoViewIfNeeded();
    await shot(page, '18-profile-edit-applied');
  });

  await step('every call the platform made', async () => {
    await page.goto(`${SIM}/calls`);
    await shot(page, '19-api-calls', { full: true });
  });

  await step('mobile: the public profile and a review', async () => {
    const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, storageState: await context.storageState() });
    const phone = await mobile.newPage();
    await phone.goto(`${SIM}/`);
    await phone.screenshot({ path: path.join(OUT, '20-mobile-public-profile.png') });
    report.screenshots.push('20-mobile-public-profile.png');
    await mobile.close();
  });

  await step('capture the demo as data', async () => {
    manage(['reputation_demo', 'capture', '--out', path.join(OUT, 'capture.json')]);
    fs.writeFileSync(path.join(OUT, 'simulator-state.json'), JSON.stringify(await (await fetch(`${SIM}/_sim/state`)).json(), null, 2) + '\n');
  });

  await browser.close();
}

let failed = false;
try {
  await main();
} catch (error) {
  failed = true;
  report.error = String(error?.stack || error);
  console.error(`\n✗ ${error?.message || error}\n  logs: ${DEMO_DIR}`);
} finally {
  report.finished_at = new Date().toISOString();
  fs.mkdirSync(OUT, { recursive: true });
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  for (const child of children) child.kill('SIGTERM');
  if (!flag('keep') && !failed) fs.rmSync(DEMO_DIR, { recursive: true, force: true });
}
console.log(failed ? 'demo failed' : `demo done: ${report.screenshots.length} screenshots in ${path.relative(ROOT, OUT)}/`);
process.exit(failed ? 1 : 0);
