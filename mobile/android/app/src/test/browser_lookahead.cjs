// Run with Playwright. CHROME_PATH can point to an existing Chromium executable.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');

async function run() {
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROME_PATH,
  });
  try {
    const page = await browser.newPage({viewport: {width: 393, height: 852}, isMobile: true});
    await page.route('**/*', route => route.fulfill({
      contentType: 'text/html',
      body: '<meta name="viewport" content="width=device-width"><style>text{display:none!important;fill:none!important}</style>',
    }));
    await page.goto('https://lichess.org/analysis/boardlens-fixture');
    await page.evaluate(() => {
      const points = {}, fen = 'start';
      for (const [file, name] of Array.from('abcdefgh').entries()) {
        for (let rank = 1; rank <= 8; rank++) points[name + rank] = [(file + .5) / 8, (8.5 - rank) / 8];
      }
      const board = {fen, points, white_bottom: true, rect: {x: 16, y: 144, width: 360, height: 360}};
      window.hints = {fen, arrows: [
        {move: 'e2e4', color: '#ffc65c', label: 1},
        {move: 'e7e5', color: '#8770ff', label: 2, dashed: true},
        {move: 'g1f3', color: '#ff797d', label: 3, dashed: true},
        {move: 'b8c6', color: '#80effa', label: 4, dashed: true},
      ]};
      window.showArrows = true;
      Object.defineProperty(window, 'chrome', {value: {
        storage: {local: {get: (_, callback) => callback({})}},
        runtime: {sendMessage: async () => ({'local:0': window.hints, arrows_visible: window.showArrows})},
      }});
      setInterval(() => window.postMessage({boardlensRead: true, boards: [board]}, location.origin), 40);
    });
    await page.addScriptTag({path: path.resolve(__dirname, '../main/assets/browser/content.js')});
    const board = page.locator('svg[data-boardlens="arrows"]');
    await page.waitForFunction(() => document.querySelectorAll('[data-boardlens-ply]').length === 4);
    assert.deepEqual(await board.locator('text').allTextContents(), ['1', '2', '3', '4']);
    assert.equal(await board.locator('path[stroke-dasharray]').count(), 3);
    assert.ok(await board.locator('text').evaluateAll(labels =>
      labels.every(label => getComputedStyle(label).display !== 'none' && getComputedStyle(label).fill === 'rgb(255, 255, 255)')));
    await page.evaluate(() => {
      window.hints.arrows = window.hints.arrows.slice(0, 2);
      window.hints.arrows[1].label = 0;
    });
    await page.waitForFunction(() => document.querySelectorAll('svg[data-boardlens="arrows"] path[stroke]').length === 2);
    assert.deepEqual(await board.locator('text').allTextContents(), ['1']);
    await page.evaluate(() => { window.showArrows = false; });
    await page.waitForFunction(() => document.querySelector('svg[data-boardlens="arrows"]').childElementCount === 0);
    console.log('Android browser overlay verified four colored arrows, visible labels, shortening, and the screen switch.');
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
