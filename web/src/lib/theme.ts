import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark" | "system";

const KEY = "localrag-theme";
const systemDark = window.matchMedia("(prefers-color-scheme: dark)");
const listeners = new Set<() => void>();

// The app's port changes at every launch and browsers store per port, so this
// lasts until the app is closed. Keeping it for good is part of #65.
let theme = read();

function read(): Theme {
  const saved = sessionStorage.getItem(KEY);
  return saved === "light" || saved === "dark" ? saved : "system";
}

function apply() {
  const dark = theme === "dark" || (theme === "system" && systemDark.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

/** Call once before the first render. */
export function startTheme() {
  apply();
  systemDark.addEventListener("change", apply);
}

export function setTheme(next: Theme) {
  theme = next;
  sessionStorage.setItem(KEY, next);
  apply();
  listeners.forEach((listener) => listener());
}

export function useTheme() {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => theme,
  );
}
