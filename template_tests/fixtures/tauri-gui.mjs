import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "playwright-core";
import { createServer } from "vite";

async function checkStarter(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.addInitScript(() => {
    // A project may change its heading independently of the generated entry point.
    window.addEventListener("DOMContentLoaded", () => document.querySelector(".intro")?.remove());
    window.isTauri = true;
    window.checks = 0;
    window.__TAURI_INTERNALS__ = {
      async invoke(command) {
        if (command === "plugin:app|version") {
          if (location.search) throw new Error("Version unavailable");
          return "1.2.3";
        }
        if (command === "check_update") window.checks++;
        return null;
      },
    };
  });
  for (const query of ["", "?no-version"]) {
    await page.goto(url + query);
    assert.equal(await page.evaluate(() => window.checks), 1);
    if (!query) {
      await page.getByRole("button", { name: /新しいバージョンを確認/ }).click();
      await page.getByRole("dialog", { name: "最新版を使用しています" }).waitFor();
      assert.equal(await page.evaluate(() => window.checks), 2);
    }
  }
  assert.deepEqual(errors, []);
  await page.close();
}

async function checkStartupEscape(browser, example) {
  const page = await browser.newPage();
  // Evaluating JS through Playwright before Esc can grant user activation and
  // hide the browser's grouped cancellation of dialogs opened at startup.
  await page.addInitScript(() => {
    window.addEventListener("load", async () => {
      const { createUpdateDialog } = await import("/src/lib/update-dialog.ts");
      document.querySelector("button[aria-label='設定']").click();
      createUpdateDialog({
        currentVersion: "1.2.3",
        version: "1.2.4",
        isBusy: () => false,
        onDismiss() {},
        onDownload: async () => null,
        onSkip: () => new Promise(() => {}),
      });
      if (location.search === "?blur") document.activeElement.blur();
      if (location.search === "?skipping") document.querySelector(".app-update-skip").click();
      location.hash = "ready";
    });
  });
  for (const query of ["", "?blur", "?skipping"]) {
    await page.goto(example + query);
    await page.waitForURL(example + query + "#ready");
    const skipping = query === "?skipping";
    if (skipping) await page.keyboard.press("Tab");
    await page.keyboard.press("Escape");
    if (skipping) await page.keyboard.press("Escape");
    assert.equal(await page.locator(".gui-settings[open]").count(), 1);
    assert.equal(await page.locator("#app-update-dialog[open]").count(), skipping ? 1 : 0);
  }
  await page.close();
}

async function checkYesNo(browser, example) {
  for (const [language, locale, title, no, yes] of [
    ["ja", "en-US", "変換を開始しますか？", "いいえ", "はい"],
    ["en", "ja-JP", "Start conversion?", "No", "Yes"],
  ]) {
    // The browser locale deliberately differs from the example's display language.
    const page = await browser.newPage({ locale });
    await page.goto(example + "?confirm=" + language);
    const start = page.getByRole("button", { name: "変換を開始" });
    const dialog = page.getByRole("dialog", { name: title });
    const buttons = dialog.getByRole("button");
    const state = page.locator("#state");
    await start.click();
    await dialog.waitFor();
    assert.deepEqual(await buttons.allTextContents(), [no, yes]);
    assert.ok(await buttons.first().evaluate((button) => button === document.activeElement));
    await page.keyboard.press("Escape");
    assert.equal(await dialog.isVisible(), false);
    assert.equal(await state.textContent(), "待機中");
    await start.click();
    await buttons.first().click();
    assert.equal(await state.textContent(), "待機中");
    await start.click();
    await buttons.last().click();
    assert.equal(await state.textContent(), "変換中");
    await page.close();
  }
}

async function checkManualUpdates(page, example) {
  const settings = page.locator(".gui-settings[open]");
  const version = page.getByRole("button", { name: /新しいバージョンを確認.*v1\.2\.3/ });
  const tip = page.locator(".gui-version .gui-tip");
  const notice = page.locator(".gui-notice[open]");
  const update = page.locator("#app-update-dialog[open]");
  for (const layout of ["long-settings", "no-settings"]) {
    const hasSettings = layout === "long-settings";
    for (const result of ["current", "error", "available"]) {
      await page.goto(example + "?" + layout + "&update=" + result);
      if (hasSettings) await page.getByRole("button", { name: "設定", exact: true }).click();
      const parent = hasSettings ? ".gui-settings-body" : "main";
      assert.equal(await page.locator(".gui-version").count(), 1);
      assert.equal(await page.locator(parent + " > .gui-version:last-child").count(), 1);
      if (hasSettings) {
        assert.ok(await settings.evaluate((el) => el.scrollHeight > el.clientHeight));
      }
      await version.hover();
      assert.equal(await version.textContent(), "v1.2.3");
      assert.equal(await tip.textContent(), "新しいバージョンを確認");
      const box = await version.boundingBox();
      const hint = await tip.boundingBox();
      const bounds = await (hasSettings ? settings : page.locator("main")).boundingBox();
      assert.ok(hint && hint.y + hint.height <= box.y && hint.x >= bounds.x);
      const right = bounds.x + bounds.width - box.x - box.width;
      const bottom = bounds.y + bounds.height - box.y - box.height;
      assert.ok(right >= 0 && right < 40 && bottom >= 0 && bottom < 40);
      await version.focus();
      await page.mouse.move(0, 0);
      assert.equal(await tip.isVisible(), false);
      assert.deepEqual(await version.boundingBox(), box);

      if (result === "current") await version.click();
      else await version.press(result === "error" ? "Enter" : "Space");
      if (result === "available") {
        await update.waitFor();
        assert.deepEqual(await update.locator("dd").allTextContents(), ["1.2.3", "1.3.0"]);
        assert.deepEqual(await update.getByRole("button").allTextContents(), [
          "あとで",
          "このバージョンはスキップ",
          "ダウンロード",
        ]);
        assert.equal(await update.locator("button:focus").textContent(), "あとで");
        await page.keyboard.press("Escape");
      } else {
        const current = result === "current";
        assert.equal(
          await notice.locator("h2").textContent(),
          current ? "最新版を使用しています" : "バージョンを確認できませんでした",
        );
        if (current) {
          assert.equal(await notice.locator("p").textContent(), "現在のバージョン：v1.2.3");
          await notice.getByRole("button", { name: "OK" }).click();
        } else {
          await page.keyboard.press("Escape");
        }
      }
      assert.equal(await notice.count(), 0);
      assert.equal(await update.count(), 0);
      assert.equal(await settings.count(), hasSettings ? 1 : 0);
      assert.ok(await version.evaluate((el) => el === document.activeElement));
    }
  }
}

async function checkDeferredNotice(page, example) {
  await page.goto(example + "?no-settings&confirm=ja");
  const button = (name) => page.getByRole("button", { name, exact: true });
  const titles = page.locator("dialog[open] h2");
  for (const choice of ["いいえ", "はい"]) {
    // Open the confirmation before the mocked IPC response reaches the updater.
    await page.evaluate(() => {
      document.querySelector(".gui-version button").click();
      document.querySelector("#start").click();
    });
    assert.deepEqual(await titles.allTextContents(), ["変換を開始しますか？"]);
    assert.ok(await button("いいえ").evaluate((el) => el === document.activeElement));
    await button(choice).click();
    if (choice === "はい") {
      await button("中止").click();
      assert.deepEqual(await titles.allTextContents(), ["処理を中止しますか？"]);
      await button("中止する").click();
    }
    await button("OK").waitFor();
    assert.deepEqual(await titles.allTextContents(), ["最新版を使用しています"]);
    await button("OK").click();
  }
}

async function checkDialogs(page) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const state = page.locator("#state");
  const confirm = page.getByRole("dialog", { name: "処理を中止しますか？" });
  const notice = page.getByRole("dialog", { name: "音声変換の見本" });
  const focused = (target) => target.evaluate((element) => element === document.activeElement);
  const colors = (target) =>
    target.evaluate((element) => {
      const style = getComputedStyle(element);
      return [style.backgroundColor, style.color, style.borderColor];
    });

  await button("変換を開始").click();
  await button("中止").click();
  await page.mouse.move(0, 0);
  assert.deepEqual(await confirm.getByRole("button").allTextContents(), ["続ける", "中止する"]);
  assert.ok(await focused(button("続ける")));
  const footer = await confirm.locator("footer").boundingBox();
  const left = await button("続ける").boundingBox();
  const right = await button("中止する").boundingBox();
  assert.equal(left.x, footer.x);
  assert.equal(right.x + right.width, footer.x + footer.width);
  assert.equal(left.y, right.y);
  const neutral = await colors(button("続ける"));
  assert.notEqual((await colors(button("中止する")))[0], neutral[0]);
  await button("続ける").click();
  assert.equal(await state.textContent(), "変換中");
  await page.keyboard.press("Escape");
  await confirm.waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await confirm.isVisible(), false);
  assert.equal(await state.textContent(), "変換中");

  await button("設定").click();
  for (const dismiss of ["OK", "Escape"]) {
    await button("見本について").click();
    await page.mouse.move(0, 0);
    assert.deepEqual(await notice.getByRole("button").allTextContents(), ["OK"]);
    const ok = button("OK");
    assert.ok(await focused(ok));
    assert.deepEqual(await colors(ok), neutral);
    const area = await notice.boundingBox();
    const box = await ok.boundingBox();
    assert.ok(Math.abs(box.x + box.width / 2 - area.x - area.width / 2) < 1);
    if (dismiss === "OK") await ok.click();
    else await page.keyboard.press("Escape");
    assert.equal(await notice.isVisible(), false);
    assert.ok(await focused(button("見本について")));
    assert.equal(await state.textContent(), "変換中");
  }

  // A startup update can arrive while settings is already open.
  await page.evaluate(async () => {
    const { createUpdateDialog } = await import("/src/lib/update-dialog.ts");
    createUpdateDialog({
      currentVersion: "1.2.3",
      version: "1.2.4",
      isBusy: () => false,
      onDismiss() {},
      onDownload: async () => null,
      onSkip: async () => {},
    });
  });
  const update = page.locator("#app-update-dialog");
  const actions = update.getByRole("button");
  assert.deepEqual(await actions.allTextContents(), [
    "あとで",
    "このバージョンはスキップ",
    "ダウンロード",
  ]);
  assert.ok(await focused(button("あとで")));
  const laterColors = await colors(button("あとで"));
  assert.equal(laterColors[0], "rgb(245, 248, 252)");
  assert.deepEqual(await colors(button("このバージョンはスキップ")), laterColors);
  assert.equal((await colors(button("ダウンロード")))[0], "rgb(23, 88, 180)");
  const [later, skip, download] = await actions.evaluateAll((buttons) =>
    buttons.map((element) => element.getBoundingClientRect().toJSON()),
  );
  const content = await update.locator("h2").boundingBox();
  assert.ok(await update.evaluate((dialog) => dialog.scrollWidth <= dialog.clientWidth));
  assert.equal(later.x, content.x);
  assert.equal(download.right, content.x + content.width);
  if (page.viewportSize().width === 320) {
    assert.ok(later.bottom < skip.top && skip.bottom < download.top);
    assert.equal(later.x, skip.x);
    assert.equal(skip.x, download.x);
  } else {
    assert.equal(later.y, skip.y);
    assert.equal(skip.y, download.y);
    assert.ok(skip.right < download.x && skip.x - later.right > download.x - skip.right);
  }
  await page.keyboard.press("Escape");
  assert.equal(await update.count(), 0);
  assert.ok(await focused(button("見本について")));
  assert.equal(await state.textContent(), "変換中");
  await page.keyboard.press("Escape");
  await button("中止").click();
  await button("中止する").click();
  assert.equal(await state.textContent(), "変換を中止しました");
}

async function checkPreview(page, example) {
  const speed = page.getByRole("combobox", { name: "再生速度" });
  const file = page.getByLabel("動画を選択");
  const video = page.locator("video");
  const seek = page.getByRole("slider", { name: "再生位置" });
  // Silent VP8 fixture: ffmpeg -f lavfi -i color=c=blue:s=32x24:r=1:d=30 -c:v libvpx -an preview.webm
  const buffer = await readFile("preview.webm");
  async function selectVideo(name) {
    await file.setInputFiles({ name, mimeType: "video/webm", buffer });
    await page.waitForFunction(() => document.querySelector("video").readyState >= 2);
    const url = await video.getAttribute("src");
    assert.match(url, /^blob:/);
    return url;
  }
  async function checkDisabled() {
    for (const control of [
      speed, seek, page.locator("#play"),
      page.locator(".gui-volume button"), page.locator(".gui-volume input"),
    ]) {
      assert.ok(await control.isDisabled());
    }
  }

  await page.goto(example + "?preview");
  await checkDisabled();
  assert.equal(await speed.inputValue(), "1");
  assert.deepEqual(await speed.locator("option").allTextContents(), [
    "0.25×", "0.5×", "0.75×", "1.0×", "1.25×", "1.5×", "1.75×", "2.0×", "3.0×", "4.0×",
  ]);
  const time = await page.locator("#time").boundingBox();
  const box = await speed.boundingBox();
  const volume = await page.locator(".gui-volume").boundingBox();
  assert.ok(time.x + time.width <= box.x && box.x + box.width <= volume.x);
  assert.ok(await page.locator(".speed svg").isVisible());
  const first = await selectVideo("first.webm");
  assert.equal(await video.evaluate((v) => v.playbackRate), 1);
  await seek.press("ArrowRight");
  await page.waitForFunction(() => document.querySelector("video").currentTime > 0);
  const position = await video.evaluate((v) => v.currentTime);
  await page.keyboard.press("Tab");
  assert.ok(await speed.evaluate((el) => el.matches(":focus-visible")));
  // Type-ahead works even where arrow keys open the native picker.
  await page.keyboard.press("4");
  assert.deepEqual(await video.evaluate((v) => [v.playbackRate, v.currentTime, v.paused]), [
    4, position, true,
  ]);

  await page.getByRole("button", { name: "再生", exact: true }).click();
  await page.waitForFunction((t) => document.querySelector("video").currentTime > t, position);
  await speed.selectOption({ label: "1.5×" });
  const [rate, current, paused] = await video.evaluate((v) => [
    v.playbackRate, v.currentTime, v.paused,
  ]);
  assert.equal(rate, 1.5);
  assert.ok(current > position && !paused);
  await page.getByRole("button", { name: "一時停止" }).click();
  // Cleanup must still release our URL if the DOM source has changed.
  await video.evaluate((v) => v.removeAttribute("src"));
  const second = await selectVideo("second.webm");
  await assert.rejects(page.evaluate((url) => fetch(url), first), /Failed to fetch/);
  assert.equal(await speed.inputValue(), "1.5");
  assert.equal(await video.evaluate((v) => v.playbackRate), 1.5);
  await file.setInputFiles([]);
  assert.equal(await video.getAttribute("src"), null);
  await assert.rejects(page.evaluate((url) => fetch(url), second), /Failed to fetch/);
  await checkDisabled();
  await file.setInputFiles({ name: "broken.webm", mimeType: "video/webm", buffer: Buffer.alloc(0) });
  await page.getByText("動画を再生できません").waitFor();
  await checkDisabled();
  await selectVideo("recovered.webm");
  assert.equal(await video.evaluate((v) => v.playbackRate), 1.5);
  await page.evaluate(() => {
    URL.createObjectURL = () => "data:video/webm,unexpected";
  });
  await file.setInputFiles({ name: "unexpected.webm", mimeType: "video/webm", buffer });
  assert.equal(await video.getAttribute("src"), null);
  await checkDisabled();
  await page.reload();
  assert.ok(await speed.isDisabled());
  assert.equal(await speed.inputValue(), "1");
  await selectVideo("third.webm");
  assert.equal(await video.evaluate((v) => v.playbackRate), 1);
}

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
  await checkStarter(browser, server.resolvedUrls.local[0]);
  await checkStartupEscape(browser, example);
  await checkYesNo(browser, example);
  const volume = page.locator(".gui-volume");
  const mute = volume.getByRole("button", { name: "プレビューのミュート" });
  const slider = volume.getByRole("slider", { name: "プレビュー音量" });
  await page.goto(example);
  await page.getByRole("button", { name: "設定", exact: true }).waitFor();
  assert.equal(await volume.count(), 0);
  assert.equal(await page.getByRole("combobox", { name: "再生速度" }).count(), 0);
  // Browsers can group dialogs opened without intervening user activation.
  await page.evaluate(() => {
    document.querySelector("#start").click();
    document.querySelector("#stop").click();
    document.querySelector("#about").click();
    document.querySelector("#about").click();
  });
  const titles = page.locator("dialog[open] h2");
  const stack = ["処理を中止しますか？", "音声変換の見本", "音声変換の見本"];
  assert.deepEqual(await titles.allTextContents(), stack);
  while (stack.length) {
    await page.keyboard.press("Escape");
    stack.pop();
    assert.deepEqual(await titles.allTextContents(), stack);
  }
  assert.equal(await page.locator("#state").textContent(), "変換中");
  await page.reload();
  await checkDialogs(page);
  await page.setViewportSize({ width: 320, height: 600 });
  await checkDialogs(page);
  await checkManualUpdates(page, example);
  await page.setViewportSize({ width: 1280, height: 720 });
  await checkManualUpdates(page, example);
  await checkDeferredNotice(page, example);
  await checkPreview(page, example);
  await slider.waitFor();

  // jsdom cannot measure real boxes or perform native keyboard activation.
  const boxes = () =>
    volume
      .locator("button, svg, input, output")
      .evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().toJSON()));
  const initial = await boxes();
  const [button, icon, track] = initial;
  assert.ok(button.width >= 42 && button.height >= 42);
  assert.equal(icon.width, 16);
  assert.equal(icon.height, 16);
  assert.equal(icon.left - button.left, button.right - icon.right);
  assert.equal(icon.top - button.top, button.bottom - icon.bottom);
  assert.ok(track.width > 100);
  const value = volume.locator("output");
  assert.ok(await value.evaluate((node) => node.scrollWidth <= node.clientWidth));
  async function check(percent, muted) {
    assert.equal(await slider.inputValue(), String(percent));
    assert.equal(await value.textContent(), percent + "%");
    assert.equal(await mute.getAttribute("aria-pressed"), String(muted));
    assert.equal(await mute.locator(".gui-slash").isVisible(), muted);
    const background = await mute.evaluate((el) => getComputedStyle(el).backgroundColor);
    assert.equal(background, "rgba(0, 0, 0, 0)");
    assert.deepEqual(await boxes(), initial);
  }

  await check(100, false);
  await mute.hover();
  await check(100, false);
  await mute.click({ position: { x: 2, y: button.height / 2 } });
  await check(0, true);
  await page.mouse.move(0, 0);
  await mute.press("Space");
  await check(100, false);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Home");
  await check(0, false);
  await page.keyboard.press("ArrowRight");
  await check(1, false);
  await page.keyboard.press("Shift+Tab");
  assert.ok(await mute.evaluate((el) => el.matches(":focus-visible")));
  assert.equal(await mute.evaluate((el) => getComputedStyle(el).outlineStyle), "solid");
  await page.keyboard.press("Enter");
  await check(0, true);
  await page.keyboard.press("Space");
  await check(1, false);
} finally {
  await browser?.close();
  await server.close();
}
