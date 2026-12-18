import { createApiKeyField, mountGui } from "../lib/tauri-gui.js";

const settings = document.querySelector<HTMLElement>("#settings")!;
const showPercent = document.querySelector<HTMLInputElement>("#show-percent")!;
const error = document.querySelector<HTMLElement>("#error")!;
const start = document.querySelector<HTMLButtonElement>("#start")!;
const stop = document.querySelector<HTMLButtonElement>("#stop")!;
const state = document.querySelector<HTMLElement>("#state")!;
const progress = document.querySelector("progress")!;
const percent = document.querySelector<HTMLElement>("#percent")!;

const key = createApiKeyField({
  id: "demo-key",
  label: "API キー（テスト用）",
  help: "見本用の demo で成功します。実際のキーは入力しないでください。",
  async test(value) {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    return value === "demo" ? null : "テスト用のキーが一致しません。";
  },
});
settings.append(key.element);
settings.remove();
const gui = mountGui({
  main: document.querySelector("main")!,
  header: document.querySelector("header")!,
  version: "1.2.3",
  ...(new URLSearchParams(location.search).has("no-settings") ? {} : { settings }),
});

function showProgress() {
  percent.textContent = showPercent.checked ? progress.value + "%" : "";
}

// Only the non-secret display preference persists. The mock key stays in memory.
const preference = "tauri-gui-example.show-percent";
try {
  showPercent.checked = localStorage.getItem(preference) === "true";
} catch {
  error.hidden = false;
  error.textContent = "ブラウザの保存領域から設定を読み込めませんでした。";
}
showProgress();
showPercent.addEventListener("change", () => {
  showProgress();
  try {
    localStorage.setItem(preference, String(showPercent.checked));
    error.hidden = true;
  } catch {
    error.hidden = false;
    error.textContent = "ブラウザの保存領域に設定を保存できませんでした。";
  }
});

start.addEventListener("click", () => {
  progress.value = 0;
  showProgress();
  state.textContent = "変換中";
  start.hidden = true;
  stop.hidden = false;
  stop.focus();

  const timer = setInterval(() => {
    progress.value++;
    showProgress();
    if (progress.value === progress.max) finish("変換が完了しました");
  }, 600);

  function finish(message: string) {
    clearInterval(timer);
    gui.setStopAction(undefined);
    state.textContent = message;
    stop.hidden = true;
    start.hidden = false;
    if (!gui.settingsDialog?.open) start.focus();
  }
  gui.setStopAction(() => finish("変換を中止しました"));
});
stop.addEventListener("click", gui.confirmStop);
