// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createApiKeyField, createHelp, mountGui } from "../src/lib/tauri-gui.js";

const main = document.createElement("main");
const header = document.createElement("header");
const settings = document.createElement("section");
let gui: ReturnType<typeof mountGui>;

beforeEach(() => {
  // Simulate the native dialog lifecycle, including the browser's Escape default.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
  main.replaceChildren(header);
  const style = document.createElement("style");
  style.textContent = readFileSync("src/lib/tauri-gui.css", "utf8");
  document.body.replaceChildren(style, main);
  gui = mountGui({ main, header, settings, version: "1.2.3" });
});

afterEach(() => gui.dispose());

function escape(options: KeyboardEventInit = {}) {
  const event = new KeyboardEvent("keydown", {
    key: "Escape",
    bubbles: true,
    cancelable: true,
    ...options,
  });
  const top = [...document.querySelectorAll<HTMLDialogElement>("dialog[open]")].at(-1);
  if (main.dispatchEvent(event) && top?.dispatchEvent(new Event("cancel", { cancelable: true }))) {
    top.close();
  }
  main.dispatchEvent(new KeyboardEvent("keyup", { key: "Escape", bubbles: true }));
}

it("keeps the settings header pinned and scrolls the version after the last setting", () => {
  expect(header.querySelector("button")?.getAttribute("aria-label")).toBe("設定");
  gui.settingsButton!.click();
  const dialog = gui.settingsDialog!;
  const bar = dialog.querySelector("header")!;
  const close = bar.querySelector("button")!;
  expect(dialog.open).toBe(true);
  expect(getComputedStyle(dialog).overflow).toBe("auto");
  expect(getComputedStyle(bar).position).toBe("sticky");
  expect(getComputedStyle(bar).insetBlockStart).toBe("0px");
  expect(bar.querySelector("h1")?.textContent).toBe("設定");
  expect(close.getAttribute("aria-label")).toBe("設定を閉じる");
  expect(close.textContent).toBe("×");
  const body = bar.nextElementSibling!;
  expect(body.firstElementChild).toBe(settings);
  const version = body.lastElementChild!;
  expect(version).toBe(settings.nextElementSibling);
  expect(version.textContent).toBe("v1.2.3");
  expect(getComputedStyle(version).textAlign).toBe("end");
  expect(dialog.querySelectorAll(".gui-version")).toHaveLength(1);
  expect(main.textContent).not.toContain("v1.2.3");
  close.click();
  expect(dialog.open).toBe(false);
});

it("keeps the version at the end of a settings-free main screen", () => {
  gui.dispose();
  gui = mountGui({ main, header, version: "2.0.0" });
  expect(header.querySelector("button")).toBeNull();
  expect(main.lastElementChild?.textContent).toBe("v2.0.0");
});

it("routes Esc to only the top modal, then settings, then a cancellable job", () => {
  const background = vi.fn();
  main.addEventListener("keydown", background);
  main.addEventListener("keyup", background);
  const stop = vi.fn();
  gui.setStopAction(stop);
  gui.settingsButton!.click();
  const other = document.createElement("dialog");
  document.body.append(other);
  other.showModal();
  escape();
  expect(other.open).toBe(false);
  expect(gui.settingsDialog!.open).toBe(true);
  escape();
  escape({ repeat: true });
  escape({ isComposing: true });
  expect(document.querySelector("dialog[open]")).toBeNull();
  escape();
  const confirmation = document.querySelector<HTMLDialogElement>("dialog[open]")!;
  expect(confirmation.textContent).toContain("処理を中止しますか？");
  escape();
  expect(confirmation.open).toBe(false);
  gui.confirmStop();
  const [resume, cancel] = confirmation.querySelectorAll("button");
  expect(resume!.textContent).toBe("続ける");
  resume!.click();
  expect(confirmation.open).toBe(false);
  expect(stop).not.toHaveBeenCalled();
  expect(background).not.toHaveBeenCalled();
  escape();
  cancel!.click();
  expect(stop).toHaveBeenCalledOnce();
  expect(confirmation.open).toBe(false);
  gui.setStopAction(stop);
  escape();
  gui.setStopAction(undefined);
  expect(confirmation.open).toBe(false);
  escape();
  expect(background).toHaveBeenCalledTimes(2);
  main.removeEventListener("keydown", background);
  main.removeEventListener("keyup", background);
});

it("labels the help icon and links its keyboard-focusable trigger to the explanation", () => {
  const help = createHelp("テスト用のキーです");
  document.body.append(help);
  const trigger = help.querySelector("button")!;
  const tip = help.querySelector('[role="tooltip"]')!;
  expect(trigger.tabIndex).toBe(0);
  expect(trigger.getAttribute("aria-describedby")).toBe(tip.id);
  expect(tip.textContent).toBe("テスト用のキーです");
  expect(getComputedStyle(tip).pointerEvents).toBe("none");
  expect(trigger.querySelector("svg circle")).toBeTruthy();
});

it("keeps the masked field unverified through pending and failed checks, until success", async () => {
  const test = vi.fn().mockResolvedValueOnce("認証エラー").mockResolvedValueOnce(null);
  const field = createApiKeyField({ id: "key", label: "API キー", test });
  const { input, element } = field;
  const plug = element.querySelector("button")!;
  const status = element.querySelector('[role="status"]')!;
  const invalid = () => input.getAttribute("aria-invalid") === "true";
  expect(input.type).toBe("password");
  expect(plug.getAttribute("aria-label")).toContain("疎通テスト");
  expect(plug.disabled).toBe(true);
  expect(invalid()).toBe(false);
  input.value = "a";
  input.dispatchEvent(new Event("input"));
  expect(invalid()).toBe(true);
  expect(status.textContent).toContain("未確認");
  plug.click();
  expect(status.textContent).toContain("確認中");
  expect(invalid()).toBe(true);
  expect(plug.disabled).toBe(true);
  await vi.waitFor(() => expect(status.textContent).toContain("認証エラー"));
  expect(invalid()).toBe(true);
  plug.click();
  await vi.waitFor(() => expect(invalid()).toBe(false));
  expect(status.textContent).toContain("成功");
  field.setValue("b");
  expect(invalid()).toBe(true);
  field.setValue("");
  expect(invalid()).toBe(false);
  expect(status.textContent).toBe("");
});

it("ignores late results even after editing back to the same key", async () => {
  let finish!: (reason: string | null) => void;
  const pending = new Promise<string | null>((resolve) => (finish = resolve));
  const test = vi.fn().mockReturnValueOnce(pending).mockRejectedValueOnce(new Error("secret"));
  const field = createApiKeyField({ id: "key", label: "API キー", test });
  const plug = field.element.querySelector("button")!;
  field.setValue("a");
  plug.click();
  field.setValue("b");
  field.setValue("a");
  finish(null);
  await pending;
  expect(field.element.textContent).toContain("未確認");
  expect(field.input.getAttribute("aria-invalid")).toBe("true");
  plug.click();
  await vi.waitFor(() => expect(field.element.textContent).toContain("失敗"));
  expect(field.element.textContent).not.toContain("secret");
});
