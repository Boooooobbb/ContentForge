import { requestData } from '@/shared/api';
import type { WeeklyTargetSetting } from '@/shared/types';

export const DEFAULT_WEEKLY_TARGET = 5;
export const MIN_WEEKLY_TARGET = 1;
export const MAX_WEEKLY_TARGET = 50;
export const WEEKLY_TARGET_PRESETS = [3, 5, 7, 10] as const;
export const WEEKLY_TARGET_STORAGE_KEY = 'contentforge:weekly_target';
export const WEEKLY_TARGET_EVENT = 'cf:weekly-target-updated';

export interface WeeklyTargetUpdatedDetail {
  weeklyTarget: number;
  publishedCount?: number;
}

export function clampWeeklyTarget(value: number): number {
  if (!Number.isFinite(value)) {
    return DEFAULT_WEEKLY_TARGET;
  }
  const rounded = Math.round(value);
  return Math.min(MAX_WEEKLY_TARGET, Math.max(MIN_WEEKLY_TARGET, rounded));
}

export function parseWeeklyTargetInput(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const parsed = Number(trimmed);
  if (
    !Number.isInteger(parsed) ||
    parsed < MIN_WEEKLY_TARGET ||
    parsed > MAX_WEEKLY_TARGET
  ) {
    return null;
  }
  return parsed;
}

export function readCachedWeeklyTarget(): number {
  if (typeof window === 'undefined') {
    return DEFAULT_WEEKLY_TARGET;
  }
  try {
    const raw = window.localStorage.getItem(WEEKLY_TARGET_STORAGE_KEY);
    if (!raw) {
      return DEFAULT_WEEKLY_TARGET;
    }
    const parsed = parseWeeklyTargetInput(raw);
    return parsed ?? DEFAULT_WEEKLY_TARGET;
  } catch {
    return DEFAULT_WEEKLY_TARGET;
  }
}

export function writeCachedWeeklyTarget(target: number): number {
  const safeTarget = clampWeeklyTarget(target);
  if (typeof window === 'undefined') {
    return safeTarget;
  }
  try {
    window.localStorage.setItem(WEEKLY_TARGET_STORAGE_KEY, String(safeTarget));
  } catch {
    // Ignore storage quota or private browsing restriction
  }
  return safeTarget;
}

export function emitWeeklyTargetUpdated(detail: WeeklyTargetUpdatedDetail): void {
  const safeTarget = writeCachedWeeklyTarget(detail.weeklyTarget);
  if (typeof window === 'undefined') {
    return;
  }
  window.dispatchEvent(
    new CustomEvent<WeeklyTargetUpdatedDetail>(WEEKLY_TARGET_EVENT, {
      detail: {
        weeklyTarget: safeTarget,
        publishedCount: detail.publishedCount,
      },
    })
  );
}

export function subscribeWeeklyTargetUpdated(
  listener: (detail: WeeklyTargetUpdatedDetail) => void
): () => void {
  if (typeof window === 'undefined') {
    return () => {};
  }
  const handleEvent: EventListener = (event) => {
    const customEvent = event as CustomEvent<WeeklyTargetUpdatedDetail>;
    if (!customEvent.detail || typeof customEvent.detail.weeklyTarget !== 'number') {
      return;
    }
    listener({
      weeklyTarget: clampWeeklyTarget(customEvent.detail.weeklyTarget),
      publishedCount: customEvent.detail.publishedCount,
    });
  };
  window.addEventListener(WEEKLY_TARGET_EVENT, handleEvent);
  return () => {
    window.removeEventListener(WEEKLY_TARGET_EVENT, handleEvent);
  };
}

export async function fetchWeeklyTarget(): Promise<{
  data: WeeklyTargetSetting;
}> {
  return requestData<WeeklyTargetSetting>(
    '/articles/weekly-target');
}

export async function updateWeeklyTarget(
  weeklyTarget: number
): Promise<{ data: WeeklyTargetSetting }> {
  const safeTarget = clampWeeklyTarget(weeklyTarget);
  const res = await requestData<WeeklyTargetSetting>(
    '/articles/weekly-target', {
      method: 'PUT',
      body: JSON.stringify({ weekly_target: safeTarget }),
    }
  );

  emitWeeklyTargetUpdated({
    weeklyTarget: res.data.weekly_target,
    publishedCount: res.data.published_count,
  });

  return res;
}
