export function formatShortDateTime(iso: string | null | undefined): string {
  if (!iso) return '时间未知';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

export function extractHost(url: string): string {
  if (!url) return '站内录入';
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

export function detectUrlInInput(raw: string): { url: string | null; remainder: string } {
  const trimmed = raw.trim();
  if (!trimmed) return { url: null, remainder: '' };

  const match = trimmed.match(/https?:\/\/[^\s<>"']+/i);
  if (!match) {
    return { url: null, remainder: trimmed };
  }
  const url = match[0].replace(/[),.;，。；！!？?]+$/, '');
  const remainder = trimmed.replace(match[0], '').trim();
  return { url, remainder };
}

export function extractIdeaTitle(raw: string): string {
  const firstLine = raw
    .split(/\r?\n/)
    .map((line) => line.replace(/^#+\s*/, '').trim())
    .find((line) => line.length > 0);
  if (!firstLine) return '临时灵感选题';
  return firstLine.length > 60 ? `${firstLine.slice(0, 60)}…` : firstLine;
}

export function formatChineseToday(): string {
  const now = new Date();
  const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  return `${now.getMonth() + 1} 月 ${now.getDate()} 日 · ${weekdays[now.getDay()]}`;
}
