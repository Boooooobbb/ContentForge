const DAY_MS = 86_400_000;
const BEIJING_OFFSET = 8 * 3_600_000;

export function poolDay(time = Date.now()): number {
  return Math.floor((time + BEIJING_OFFSET) / DAY_MS);
}

export function nextPoolReset(time = Date.now()): number {
  return (poolDay(time) + 1) * DAY_MS - BEIJING_OFFSET - time;
}

interface CacheEntry<T> {
  data: T;
  updatedAt: number;
}

const MEMORY_CACHE = new Map<string, CacheEntry<unknown>>();
const IN_FLIGHT = new Map<string, Promise<unknown>>();
const DEFAULT_MAX_AGE_MS = 180_000;

export function getCached<T>(
  key: string,
  maxAgeMs: number = DEFAULT_MAX_AGE_MS
): T | null {
  const entry = MEMORY_CACHE.get(key);
  if (!entry) return null;
  if (poolDay(entry.updatedAt) !== poolDay() || Date.now() - entry.updatedAt > maxAgeMs) {
    MEMORY_CACHE.delete(key);
    return null;
  }
  return entry.data as T;
}

export function setCached<T>(key: string, data: T): T {
  MEMORY_CACHE.set(key, {
    data,
    updatedAt: Date.now(),
  });
  return data;
}

export function invalidateCache(prefixOrKey: string): void {
  if (!prefixOrKey) {
    MEMORY_CACHE.clear();
    return;
  }
  for (const key of Array.from(MEMORY_CACHE.keys())) {
    if (key === prefixOrKey || key.startsWith(prefixOrKey)) {
      MEMORY_CACHE.delete(key);
    }
  }
}

export async function dedupeInFlight<T>(
  key: string,
  fetcher: () => Promise<T>
): Promise<T> {
  const existing = IN_FLIGHT.get(key) as Promise<T> | undefined;
  if (existing) {
    return existing;
  }
  const promise = fetcher().finally(() => {
    IN_FLIGHT.delete(key);
  });
  IN_FLIGHT.set(key, promise);
  return promise;
}
