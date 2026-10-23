/** The configuration section nav's counts (ADR 0082). */

import { request } from "./api";

export type ConfigSummary = { coverage: number; practices: number; aliases: number; prices: number };

export function getConfigSummary(signal?: AbortSignal): Promise<ConfigSummary> {
  return request<ConfigSummary>("/admin/config/summary", { signal });
}

const CHANGED = "labo:config-changed";

/** A configuration page (re)loaded its rows: the nav's counts may be stale. */
export function announceConfigChange(): void {
  window.dispatchEvent(new Event(CHANGED));
}

export function onConfigChange(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}
