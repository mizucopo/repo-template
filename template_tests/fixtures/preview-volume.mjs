import assert from "node:assert/strict";
import { chromium } from "playwright-core";
import { createServer } from "vite";

const server = await createServer({
  configFile: false,
  server: { host: "127.0.0.1", port: 0, hmr: false },
});
let browser;
try {
  await server.listen();
  browser = await chromium.launch({ executablePath: process.argv[2] });
  const page = await browser.newPage();
  const example = server.resolvedUrls.local[0] + "src/examples/tauri-gui.html";
  const volume = page.locator(".gui-volume");
  const mute = volume.getByRole("button", { name: "プレビューのミュート" });
  const slider = volume.getByRole("slider", { name: "プレビュー音量" });
  await page.goto(example);
  await page.getByRole("button", { name: "設定", exact: true }).waitFor();
  assert.equal(await volume.count(), 0);
  await page.goto(example + "?preview");
  await slider.waitFor();

  // jsdom cannot measure real boxes or perform native keyboard activation.
  const boxes = () =>
    volume
      .locator("button, svg, input, output")
      .evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().toJSON()));
  const initial = await boxes();
  assert.ok(initial[0].width >= 42 && initial[0].height >= 42);
  assert.ok(initial[2].width > 100);
  const value = volume.locator("output");
  assert.ok(await value.evaluate((node) => node.scrollWidth <= node.clientWidth));
  async function check(percent, muted) {
    assert.equal(await slider.inputValue(), String(percent));
    assert.equal(await value.textContent(), percent + "%");
    assert.equal(await mute.getAttribute("aria-pressed"), String(muted));
    assert.equal(await mute.locator(".gui-slash").isVisible(), muted);
    assert.deepEqual(await boxes(), initial);
  }

  await check(100, false);
  await mute.click();
  await check(0, true);
  await mute.press("Space");
  await check(100, false);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Home");
  await check(0, false);
  await page.keyboard.press("ArrowRight");
  await check(1, false);
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  await check(0, true);
  await page.keyboard.press("Space");
  await check(1, false);
} finally {
  await browser?.close();
  await server.close();
}
