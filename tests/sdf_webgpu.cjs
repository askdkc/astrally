// Optional browser driver for test_sdf_webgpu. Use an isolated, offline Chrome context.
const { chromium } = require('playwright');
const { join } = require('node:path');
const { pathToFileURL } = require('node:url');
const root = process.argv[2];

async function test() {
  const browser = await chromium.launch({channel:'chrome', headless:true, args:['--enable-gpu']});
  try {
    const page = await browser.newPage({viewport:{width:640,height:400}, offline:true});
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    page.on('console', msg => console.log(msg.text()));
    async function capture(name) {
      await page.waitForTimeout(230);
      const status = page.locator('pre');
      if (await status.isVisible()) throw Error(await status.textContent());
      if (errors.length) throw Error(errors.join('\n'));
      await page.screenshot({path:join(root, name+'.png')});
    }
    for (const name of ['sphere', 'seam', 'islands']) {
      await page.goto(pathToFileURL(join(root, name+'.html')).href);
      await page.waitForFunction(() => document.querySelector('pre').hidden ||
        !document.querySelector('pre').textContent.startsWith('Starting'));
      await page.keyboard.press('h');
      await capture(name);
    }
    await page.keyboard.down('w');
    await page.waitForTimeout(350);
    await page.keyboard.up('w');
    await capture('move');
    await page.keyboard.press('r');
    await page.mouse.move(240,200);
    await page.mouse.down();
    await page.mouse.move(360,240,{steps:3});
    await page.mouse.up();
    await capture('look');
    await page.keyboard.press('r');
    await page.mouse.wheel(0,-200);
    await capture('zoom');
    await page.keyboard.press('r');
    await capture('reset');
  } finally {
    await browser.close();
  }
}
test().catch(error => {console.error(error); process.exitCode = 1;});
