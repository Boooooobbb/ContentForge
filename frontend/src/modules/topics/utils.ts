import type { TopicBriefing, TopicStatus } from '@/shared/types';

export type TopicDeskFilter = 'writable' | 'starred' | 'drafted' | 'ignored' | 'all';

export type TopicRecommendationSort =
  | 'balanced'
  | 'diversity'
  | 'novelty'
  | 'timeliness'
  | 'relevance'
  | 'depth'
  | 'heat';

export function formatShortDateTime(iso: string | null | undefined): string {
  if (!iso) return '时间未知';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

export function getDeskFilterOptions(): Array<{ value: TopicDeskFilter; label: string }> {
  return [
    { value: 'writable', label: '热点前四' },
    { value: 'starred', label: '已标星' },
    { value: 'drafted', label: '已成稿' },
    { value: 'ignored', label: '已忽略' },
    { value: 'all', label: '全部' },
  ];
}

export function isWritableStatus(status: TopicStatus): boolean {
  return status === 'pending' || status === 'starred' || status === 'selected';
}

export function matchesDeskFilter(topic: TopicBriefing, filter: TopicDeskFilter): boolean {
  if (filter === 'all') return true;
  if (filter === 'writable') return isWritableStatus(topic.status);
  return topic.status === filter;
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
