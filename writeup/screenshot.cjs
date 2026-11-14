// Screenshot the app with the demo conversation open: node writeup/screenshot.cjs <url> <out.png> <sidebar text>
const { chromium } = require('playwright');
(async () => {
  const [url, out, pick] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
  await page.goto(url, { waitUntil: 'networkidle' });
  if (pick) await page.getByText(pick, { exact: false }).first().click();
  await page.mouse.move(900, 300); // keep the cursor and focus off the list, so no row shows its action buttons
  await page.evaluate(() => document.activeElement?.blur())
  await page.waitForTimeout(1500);
  await page.screenshot({ path: out });
  await browser.close();
})();
