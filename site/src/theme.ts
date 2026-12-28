import { useSyncExternalStore } from 'react';

export type ThemeMode = 'light' | 'dark';

const listeners = new Set<() => void>();
let cached: ThemeMode | null = null;

function detect(): ThemeMode {
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

function emit() {
  for (const fn of listeners) fn();
}

export function useTheme() {
  const mode = useSyncExternalStore(
    (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    () => {
      if (cached === null) cached = detect();
      return cached;
    },
    () => 'light' as ThemeMode,
  );
  return {
    mode,
    set(next: ThemeMode) {
      cached = next;
      document.documentElement.dataset.theme = next;
      emit();
    },
    toggle() {
      const next = cached === 'dark' ? 'light' : 'dark';
      cached = next;
      document.documentElement.dataset.theme = next;
      emit();
    },
  };
}

export type Lang = 'en' | 'zh';

function detectLang(): Lang {
  const nav = (navigator.languages?.[0] ?? navigator.language ?? 'en').toLowerCase();
  return nav.startsWith('zh') ? 'zh' : 'en';
}

let lang: Lang = detectLang();
const langListeners = new Set<() => void>();

export function useLang(): [Lang, (next: Lang) => void] {
  const value = useSyncExternalStore(
    (fn) => {
      langListeners.add(fn);
      return () => langListeners.delete(fn);
    },
    () => lang,
    () => 'en' as Lang,
  );
  return [
    value,
    (next: Lang) => {
      lang = next;
      document.documentElement.lang = next === 'zh' ? 'zh-CN' : 'en';
      for (const fn of langListeners) fn();
    },
  ];
}

export function initShell() {
  document.documentElement.lang = detectLang() === 'zh' ? 'zh-CN' : 'en';
  cached = detect();
  document.documentElement.dataset.theme = cached;
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
    cached = e.matches ? 'dark' : 'light';
    document.documentElement.dataset.theme = cached;
    emit();
  });
}
