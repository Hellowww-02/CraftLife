import { apiGet } from '@craftlife/core';

const cache: Record<string, string> = {};
let latestRequest = 0;

/** Load into a temporary dictionary so a slower earlier language cannot overwrite a newer choice. */
export async function loadMessages(lang: 'id' | 'en'): Promise<boolean> {
  const request = ++latestRequest;
  const messages: Record<string, string> = {};
  try {
    const res = await fetch('/i18n/messages.json');
    if (res.ok) {
      const bundled = await res.json();
      Object.assign(messages, bundled[lang] || {});
    }
  } catch {
    /* optional bundle */
  }
  try {
    const data = await apiGet<{ messages: Record<string, string> }>(`/api/i18n?lang=${lang}`);
    Object.assign(messages, data.messages || {});
  } catch {
    /* bundled messages remain usable offline */
  }
  if (request !== latestRequest || !Object.keys(messages).length) return false;
  for (const key of Object.keys(cache)) delete cache[key];
  Object.assign(cache, messages);
  return true;
}

export function t(key: string, fallback: string): string {
  return cache[key] || fallback;
}
