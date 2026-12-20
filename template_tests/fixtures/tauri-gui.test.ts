// @vitest-environment jsdom

import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  createApiKeyField,
  createHelp,
  createPreviewVolume,
  mountGui,
} from "../src/lib/tauri-gui.js";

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
  const target = top ?? main;
  if (
    target.dispatchEvent(event) &&
    top?.dispatchEvent(new Event("cancel", { cancelable: true }))
  ) {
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

it("mutes only the selected preview and restores its exact volume without seeking", () => {
  expect(main.querySelector(".gui-volume")).toBeNull();
  const video = document.createElement("video");
  video.volume = 0.376;
  video.currentTime = 15;
  video.playbackRate = 1.5;
  const other = new Audio();
  const volume = createPreviewVolume(video);
  main.append(volume.element);
  const mute = volume.element.querySelector("button")!;
  const slider = volume.element.querySelector("input")!;
  const value = volume.element.querySelector("output")!;
  const slash = mute.querySelector(".gui-slash")!;
  const waves = mute.querySelector(".gui-waves")!;
  function check(muted: boolean, percent: number) {
    expect(video.muted).toBe(muted);
    expect(video.volume).toBe(0.376);
    expect(mute.getAttribute("aria-pressed")).toBe(String(muted));
    expect(getComputedStyle(slash).display === "none").toBe(!muted);
    expect(getComputedStyle(waves).display === "none").toBe(muted);
    expect(slider.valueAsNumber).toBe(percent);
    expect(slider.getAttribute("aria-valuetext")).toBe(percent + "%");
    expect(value.value).toBe(percent + "%");
  }
  check(false, 38);
  mute.click();
  check(true, 0);
  expect(other.muted).toBe(false);
  mute.click();
  check(false, 38);
  expect(video.currentTime).toBe(15);
  expect(video.playbackRate).toBe(1.5);
  volume.dispose();
  expect(main.contains(volume.element)).toBe(false);
});

it("tracks external audio changes and lets the slider set a new volume while muted", () => {
  const audio = new Audio();
  audio.muted = true;
  const volume = createPreviewVolume(audio);
  const mute = volume.element.querySelector("button")!;
  const slider = volume.element.querySelector("input")!;
  expect(slider.value).toBe("0");
  expect([slider.type, slider.min, slider.max, slider.step]).toEqual(["range", "0", "100", "1"]);
  for (const percent of [27, 0, 100]) {
    slider.valueAsNumber = percent;
    slider.dispatchEvent(new Event("input"));
    expect(audio.muted).toBe(false);
    expect(audio.volume).toBe(percent / 100);
    expect(slider.getAttribute("aria-valuetext")).toBe(percent + "%");
    mute.click();
    mute.click();
    expect(slider.valueAsNumber).toBe(percent);
  }
  volume.setDisabled(true);
  expect(mute.disabled && slider.disabled).toBe(true);
  volume.setDisabled(false);
  expect(mute.disabled || slider.disabled).toBe(false);
  audio.volume = 0.42;
  audio.dispatchEvent(new Event("volumechange"));
  expect(slider.value).toBe("42");
  volume.dispose();
  audio.muted = true;
  audio.dispatchEvent(new Event("volumechange"));
  expect(slider.value).toBe("42");
});

it("leaves speaker and slider keys to the native controls before playback shortcuts", () => {
  const volume = createPreviewVolume(new Audio());
  main.append(volume.element);
  const mute = volume.element.querySelector("button")!;
  const slider = volume.element.querySelector("input")!;
  expect(mute.type).toBe("button");
  expect(mute.getAttribute("aria-label")).toBe("プレビューのミュート");
  expect(slider.getAttribute("aria-label")).toBe("プレビュー音量");
  const playback = vi.fn();
  main.addEventListener("keydown", playback);
  function press(target: HTMLElement, key: string) {
    const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
    expect(target.dispatchEvent(event)).toBe(true);
  }
  press(mute, "Enter");
  press(mute, " ");
  press(slider, "ArrowLeft");
  press(slider, "ArrowRight");
  expect(playback).not.toHaveBeenCalled();
  press(slider, " ");
  expect(playback).toHaveBeenCalledOnce();
  main.removeEventListener("keydown", playback);
  volume.dispose();
});

it("only performs the named action on explicit confirmation", () => {
  const onConfirm = vi.fn();
  function open() {
    gui.confirm({
      title: "上書きしますか？",
      message: "<demo>.mp3",
      confirmLabel: "上書きする",
      onConfirm,
    });
    return document.querySelector<HTMLDialogElement>("dialog[open]")!;
  }

  const dialog = open();
  expect(dialog.getAttribute("aria-label")).toBe("上書きしますか？");
  const description = document.getElementById(dialog.getAttribute("aria-describedby")!);
  expect(description?.textContent).toBe("<demo>.mp3");
  const buttons = [...dialog.querySelectorAll("button")];
  expect(buttons.map((button) => button.textContent)).toEqual(["キャンセル", "上書きする"]);
  expect(buttons[0]!.autofocus).toBe(true);
  expect(buttons[1]!.classList.contains("gui-primary")).toBe(true);
  buttons[0]!.click();
  expect(dialog.open).toBe(false);
  const cancelled = open();
  escape();
  expect(cancelled.open).toBe(false);
  buttons[1]!.click();
  expect(onConfirm).not.toHaveBeenCalled();

  const accepted = open();
  const execute = accepted.querySelector<HTMLButtonElement>("button.gui-primary")!;
  execute.click();
  execute.click();
  expect(onConfirm).toHaveBeenCalledOnce();
  expect(accepted.open).toBe(false);
});

it("dismisses only the notice above a confirmation and cancels pending actions on disposal", () => {
  const onConfirm = vi.fn();
  gui.confirm({ title: "削除しますか？", confirmLabel: "削除する", danger: true, onConfirm });
  const dialog = document.querySelector<HTMLDialogElement>("dialog[open]")!;
  const execute = dialog.querySelector<HTMLButtonElement>("button.gui-danger")!;
  for (const dismiss of ["OK", "Escape"]) {
    gui.notify({ title: "お知らせ" });
    const notice = document.querySelector<HTMLDialogElement>("dialog.gui-notice[open]")!;
    const buttons = notice.querySelectorAll("button");
    expect(buttons).toHaveLength(1);
    expect(buttons[0]!.textContent).toBe("OK");
    expect(buttons[0]!.autofocus).toBe(true);
    if (dismiss === "OK") buttons[0]!.click();
    else escape();
    expect(notice.open).toBe(false);
    expect(dialog.open).toBe(true);
  }
  gui.dispose();
  expect(document.querySelector("dialog")).toBeNull();
  execute.click();
  expect(onConfirm).not.toHaveBeenCalled();
});

it("routes Esc to only the top modal, then settings, then a cancellable job", () => {
  const background = vi.fn();
  document.addEventListener("keydown", background);
  document.addEventListener("keyup", background);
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
  const resume = document.querySelector<HTMLButtonElement>("dialog[open] button")!;
  expect(resume.textContent).toBe("続ける");
  resume.click();
  expect(document.querySelector("dialog[open]")).toBeNull();
  expect(stop).not.toHaveBeenCalled();
  expect(background).not.toHaveBeenCalled();
  escape();
  document.querySelector<HTMLButtonElement>("dialog[open] .gui-danger")!.click();
  expect(stop).toHaveBeenCalledOnce();
  expect(document.querySelector("dialog[open]")).toBeNull();
  gui.setStopAction(stop);
  escape();
  const pending = document.querySelector<HTMLDialogElement>("dialog[open]")!;
  gui.notify({ title: "処理が完了しました" });
  gui.setStopAction(undefined);
  expect(pending.open).toBe(false);
  expect(document.querySelector("dialog[open]")?.textContent).toContain("処理が完了しました");
  escape();
  expect(background).not.toHaveBeenCalled();
  escape();
  expect(background).toHaveBeenCalledTimes(2);
  document.removeEventListener("keydown", background);
  document.removeEventListener("keyup", background);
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
