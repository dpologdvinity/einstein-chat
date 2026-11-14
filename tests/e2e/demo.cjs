// Run against a demo server:  PUBLIC_DEMO=1 uvicorn server:app --port 8011
//   node tests/e2e/demo.cjs http://localhost:8011/   (needs the playwright package; PW_EXE may point at a Chromium binary)
// Browser test of the public demo: key banner, missing/bad key messages, visitor isolation, console errors.
const { chromium } = require('playwright');
const assert = (ok, msg) => { if (!ok) { console.log('FAIL', msg); process.exitCode = 1 } else console.log('ok  ', msg) };
(async () => {
  const url = process.argv[2];
  const browser = await chromium.launch({ executablePath: process.env.PW_EXE });
  const errors = [];
  const watch = (page) => page.on('console', (m) => {
    if (m.type() === 'error' && !/status of 40[01]/.test(m.text())) errors.push(m.text())
  }) || page.on('pageerror', (e) => errors.push(String(e)));
  const a = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const pa = await a.newPage(); watch(pa);
  await pa.goto(url, { waitUntil: 'networkidle' });
  await pa.screenshot({ path: process.env.SHOT || 'welcome.png' });
  assert(await pa.getByText('This demo runs on your own Gemini API key').isVisible(), 'key banner shows without a key');
  assert(await pa.getByRole('button', { name: /Gemini API key \(needed\)/ }).isVisible(), 'sidebar key button says needed');
  await pa.getByRole('button', { name: '+ New conversation' }).click();
  await pa.getByRole('button', { name: 'Start', exact: true }).click();
  await pa.getByPlaceholder('Write to Einstein…').fill('What is light?');
  await pa.keyboard.press('Enter');
  await pa.getByRole('alert').waitFor();
  const missing = await pa.getByRole('alert').innerText();
  assert(/No Gemini API key was sent/.test(missing) && /Gemini API key" in the sidebar/.test(missing), `missing-key message: ${missing}`);
  await pa.getByRole('button', { name: /Gemini API key/ }).click();
  await pa.getByLabel('Gemini API key').fill('not-a-real-key-123');
  await pa.getByRole('button', { name: 'Save', exact: true }).click();
  assert(!(await pa.getByText('This demo runs on your own Gemini API key').isVisible()), 'banner hides once a key is saved');
  assert(await pa.getByRole('button', { name: /Gemini API key ✓|Close/ }).first().isVisible(), 'key panel shows saved state');
  await pa.getByPlaceholder('Write to Einstein…').fill('What is light?');
  await pa.keyboard.press('Enter');
  await pa.waitForFunction(() => /rejected/.test(document.querySelector('[role=alert]')?.innerText || ''), null, { timeout: 30000 });
  const bad = await pa.getByRole('alert').innerText();
  assert(/rejected/.test(bad), `bad-key message: ${bad}`);
  assert(await pa.getByPlaceholder('Write to Einstein…').inputValue() === 'What is light?', 'the unsent text is kept');
  const stored = await pa.evaluate(() => ({ id: localStorage.getItem('einstein-visitor-id'), key: localStorage.getItem('einstein-gemini-key') }));
  assert(/^[0-9a-f]{32}$/.test(stored.id), 'visitor id is 32 hex characters');
  await pa.evaluate(async (id) => {  // a titled chat is listed even with no turns
    const h = { 'X-Visitor-Id': id, 'Content-Type': 'application/json' }
    const [c] = await (await fetch('/api/conversations', { headers: h })).json().then((l) => l.length ? l : fetch('/api/conversations', { method: 'POST', headers: h, body: '{}' }).then((r) => r.json()).then((x) => [x]))
    await fetch(`/api/conversations/${c.conversation_id}`, { method: 'PATCH', headers: h, body: JSON.stringify({ title: 'Alice chat' }) })
  }, stored.id);
  await pa.reload({ waitUntil: 'networkidle' });
  const rowsA = await pa.locator('.conv-item').count();
  const b = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const pb = await b.newPage(); watch(pb);
  await pb.goto(url, { waitUntil: 'networkidle' });
  assert(rowsA >= 1 && (await pb.locator('.conv-item').count()) === 0, `visitor B sees none of A's ${rowsA} conversation(s)`);
  assert(!(await pa.getByText('This demo runs on your own Gemini API key').isVisible()), 'the saved key survives a reload');
  await pa.getByRole('button', { name: /Gemini API key/ }).click();
  await pa.getByRole('button', { name: 'Clear' }).click();
  assert(await pa.getByText('This demo runs on your own Gemini API key').isVisible(), 'banner returns after Clear');
  assert(await pa.evaluate(() => localStorage.getItem('einstein-gemini-key')) === null, 'Clear removes the key');
  // Plain HTTP on another host has no crypto.randomUUID, and some browsers block storage in iframes: still works.
  const c = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  await c.addInitScript(() => {
    delete Crypto.prototype.randomUUID
    Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('blocked', 'SecurityError') } })
  });
  const pc = await c.newPage(); watch(pc);
  await pc.goto(url, { waitUntil: 'networkidle' });
  assert(await pc.getByText('This demo runs on your own Gemini API key').isVisible(), 'works without randomUUID or storage');
  await pc.getByRole('button', { name: '+ New conversation' }).click();
  await pc.getByRole('button', { name: 'Start', exact: true }).click();
  await pc.getByPlaceholder('Write to Einstein…').waitFor({ timeout: 10000 });
  assert(true, 'can start a conversation without storage');
  assert(errors.length === 0, `no console errors ${JSON.stringify(errors)}`);
  await browser.close();
})();
