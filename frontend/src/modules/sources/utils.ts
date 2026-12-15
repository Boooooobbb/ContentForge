import type { BadgeVariant } from '@/shared/components/ui';
import type { DedupReason, FetchMode, RecommendedFeedPreset } from './types';

export const RECOMMENDED_RSS_PRESETS: RecommendedFeedPreset[] = [
  {
    name: 'AIHOT · 热点榜 Top 10',
    url: 'https://aihot.news/api/v1/agent/hot',
    tags: ['AI', '热点榜'],
    ip_topic: 'AI 提效实战派',
    weight: 10,
    fetch_interval_minutes: 60,
    description: '按名次同步热点事件，显示信源数与最新进展时间',
  },
  {
    name: 'AIHOT · 数字生命卡兹克 AI 精选',
    url: 'https://aihot.news/feed/full.xml',
    tags: ['AI', '大模型', '快讯', '产品', '精选'],
    ip_topic: 'AI 提效实战派',
    weight: 9,
    fetch_interval_minutes: 180,
    description: '数字生命卡兹克出品的 AI 行业精选全文日报，覆盖模型发布、产品与论文',
  },
  {
    name: '少数派 · 效率工作流',
    url: 'https://sspai.com/feed',
    tags: ['效率工具', '实测', '工作流'],
    ip_topic: 'AI 提效实战派',
    weight: 8,
    fetch_interval_minutes: 360,
    description: '中文效率工具测评、工作流与数码实战',
  },
  {
    name: '阮一峰的网络日志',
    url: 'https://www.ruanyifeng.com/blog/atom.xml',
    tags: ['科技周刊', '工程视野', 'AI动态'],
    ip_topic: 'AI 提效实战派',
    weight: 9,
    fetch_interval_minutes: 360,
    description: '高质量中文科技周刊与工程技术精选',
  },
  {
    name: 'Hacker News · AI & Agent',
    url: 'https://hnrss.org/newest?q=LLM+OR+Agent',
    tags: ['开源', '工程实战', 'Agent'],
    ip_topic: 'AI 提效实战派',
    weight: 8,
    fetch_interval_minutes: 180,
    description: '一线开发者实时讨论、开源项目与工程复盘',
  },
  {
    name: 'Hugging Face Blog',
    url: 'https://huggingface.co/blog/feed.xml',
    tags: ['开源模型', '大模型', '技术拆解'],
    ip_topic: 'AI 提效实战派',
    weight: 9,
    fetch_interval_minutes: 240,
    description: '开源大模型、评测基准与工程教程一手源',
  },
  {
    name: 'OpenAI News',
    url: 'https://openai.com/news/rss.xml',
    tags: ['大模型', '模型发布', 'Agent'],
    ip_topic: 'AI 提效实战派',
    weight: 10,
    fetch_interval_minutes: 180,
    description: '一手模型发布、产品更新与研究公告',
  },
];

export const TIME_WINDOW_OPTIONS: Array<{ label: string; hours: number | null; hint?: string }> = [
  { label: '今日全部', hours: null },
  { label: '今日近 1 小时', hours: 1 },
  { label: '今日近 3 小时', hours: 3 },
  { label: '今日近 6 小时', hours: 6 },
  { label: '今日近 12 小时', hours: 12 },
];

export const SCHEDULER_TICK_OPTIONS: Array<{ seconds: number; label: string }> = [
  { seconds: 300, label: '每 5 分钟检查' },
  { seconds: 900, label: '每 15 分钟检查' },
  { seconds: 1800, label: '每 30 分钟检查' },
  { seconds: 3600, label: '每 60 分钟检查' },
];

export function formatDateTime(iso: string | null | undefined, emptyText = '尚未抓取'): string {
  if (!iso) return emptyText;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function formatShortDateTime(iso: string | null | undefined, emptyText = '--'): string {
  if (!iso) return emptyText;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number): string => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(
    date.getMinutes(),
  )}`;
}

export function formatInterval(minutes: number): string {
  if (minutes <= 0) return '仅手动';
  if (minutes < 60) return `每 ${minutes} 分钟`;
  const hours = minutes / 60;
  if (Number.isInteger(hours)) {
    if (hours === 24) return '每日 1 次';
    return `每 ${hours} 小时`;
  }
  return `每 ${minutes} 分钟`;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || Number.isNaN(ms) || ms < 0) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function parseTagsInput(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[,，、\s]+/)
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
    ),
  );
}

export function formatTagsInput(tags: readonly string[]): string {
  return tags.join(', ');
}

export function extractDomain(url: string): string {
  if (!url) return '';
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

export function formatFetchModeLabel(
  mode?: FetchMode,
  hasFailures?: boolean,
): {
  label: string;
  variant: BadgeVariant;
} {
  switch (mode) {
    case 'live':
      return { label: '实时 RSS 抓取', variant: 'teal' };
    case 'not_modified':
      return { label: '无新更新（304 缓存命中）', variant: 'slate' };
    case 'failed':
      return { label: '抓取失败（未写入假数据）', variant: 'rose' };
    case 'mixed':
      if (hasFailures === false) {
        return { label: '混合结果（实时 + 304/缓存）', variant: 'slate' };
      }
      return { label: '部分成功（含失败源）', variant: 'rose' };
    default:
      return { label: '实时 RSS 抓取', variant: 'teal' };
  }
}

export function formatDedupReason(
  reason: DedupReason | null | undefined,
  similarity?: number | null,
): string {
  if (reason === 'url') {
    return 'URL 完全 / 追踪参数归一命中';
  }
  if (reason === 'title_similarity') {
    const pct =
      typeof similarity === 'number' && !Number.isNaN(similarity)
        ? `${Math.round(similarity * 100)}%`
        : '≥85%';
    return `标题相似度 ${pct} 命中`;
  }
  return '去重规则命中';
}

export function formatSchedulerSummary(
  summary: string | Record<string, unknown> | null | undefined,
): string | null {
  if (!summary) return null;
  if (typeof summary === 'string') return summary;
  const due = typeof summary.due_count === 'number' ? summary.due_count : null;
  const inserted = typeof summary.inserted_count === 'number' ? summary.inserted_count : null;
  const dedup =
    typeof summary.deduplicated_count === 'number' ? summary.deduplicated_count : null;
  const fetched = typeof summary.fetched_count === 'number' ? summary.fetched_count : null;
  const failed =
    typeof summary.failed_sources_count === 'number' ? summary.failed_sources_count : null;
  if (inserted !== null && dedup !== null) {
    const parts: string[] = [];
    if (due !== null) parts.push(`到期 ${due} 源`);
    if (fetched !== null) parts.push(`扫描 ${fetched} 条`);
    parts.push(`新增 ${inserted} 条`);
    parts.push(`去重 ${dedup} 条`);
    if (failed !== null && failed > 0) parts.push(`失败 ${failed} 源`);
    return parts.join(' · ');
  }
  if (typeof summary.message === 'string') return summary.message;
  return null;
}

export function extractFirstNonEmptyLine(text: string): string {
  const line = text
    .split(/\r?\n/)
    .map((l) => l.replace(/^#+\s*/, '').trim())
    .find((l) => l.length > 0);
  return line ? line.slice(0, 100) : '';
}

export function downloadTextFile(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(objectUrl);
}
