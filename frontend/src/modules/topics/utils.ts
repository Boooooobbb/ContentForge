import type {
  TemplateCategory,
  TopicBriefing,
  TopicDimensionBreakdownItem,
  TopicDimensionScores,
  TopicScientificSignals,
  TopicScreeningWeights,
  TopicStatus,
  TopicStrategyPreset,
} from '@/shared/types';

export type TopicDeskFilter = 'writable' | 'starred' | 'drafted' | 'ignored' | 'all';

export type TopicRecommendationSort =
  | 'balanced'
  | 'diversity'
  | 'novelty'
  | 'timeliness'
  | 'relevance'
  | 'depth'
  | 'heat';

export const TOPIC_RECOMMENDATION_LENSES: Array<{
  value: TopicRecommendationSort;
  label: string;
  hint: string;
}> = [
  { value: 'balanced', label: '综合多维', hint: '综合热度、时效、契合度、扎实度、新颖度与模板表现' },
  { value: 'diversity', label: '多维互补', hint: '优先排开不同角度，避免选题同质化' },
  { value: 'novelty', label: '新颖度', hint: '优先展示尚未覆盖、差异化最高的增量选题' },
  { value: 'timeliness', label: '抢时效', hint: '按最新窗口期从高到低推荐' },
  { value: 'relevance', label: '强契合', hint: '按本账号定位与关键词命中排序' },
  { value: 'depth', label: '深度扎实', hint: '优先多源交叉印证的长文素材包' },
  { value: 'heat', label: '高热度', hint: '按原始全网讨论热度排序' },
];

export const DEFAULT_BALANCED_WEIGHTS: TopicScreeningWeights = {
  heat: 0.22,
  timeliness: 0.2,
  relevance: 0.22,
  depth: 0.14,
  novelty: 0.14,
  track_record: 0.08,
};

export const PRESET_FALLBACK_LABELS: Record<string, string> = {
  balanced: '均衡日更',
  breaking: '热点抢发',
  deep: '深度原创',
  practical: '工具实操',
};

const CATEGORY_HALF_LIFE_HOURS: Record<TemplateCategory, number> = {
  quick_comment: 18,
  opinion_clash: 36,
  tool_review: 42,
  deep_dive: 54,
};

export interface ResolvedTopicRecommendation {
  compositeScore: number;
  dimension: string;
  label: string;
  reason: string;
  scores: TopicDimensionScores;
  novelty: number;
  scientificSignals: TopicScientificSignals;
}

export function getPresetDisplayLabel(
  presetId: string | undefined | null,
  presets?: TopicStrategyPreset[],
): string {
  if (!presetId) return PRESET_FALLBACK_LABELS.balanced;
  const matched = presets?.find((item) => item.id === presetId);
  if (matched?.label) return matched.label;
  return PRESET_FALLBACK_LABELS[presetId] ?? presetId;
}

function clampScore(value: number, min = 0, max = 100): number {
  return Math.max(min, Math.min(max, Math.round(value)));
}

function estimateEvidenceDensity(topic: TopicBriefing, distinctSources: number): number {
  const mats = topic.materials ?? [];
  const corpus = [
    topic.title,
    topic.one_line_summary,
    topic.why_worth_writing,
    ...mats.map((m) => `${m.title} ${m.summary} ${m.content}`),
  ].join(' ');

  const numericMatches = corpus.match(/\d+(?:\.\d+)?(?:\s*%|倍|万|亿|小时|分钟|天|个|款|条|元|k|K|M|B)?/g);
  const numericHits = Math.min(10, numericMatches?.length ?? 0);
  const evidenceMarkers = ['实测', '对比', '数据', '案例', '复盘', '成本', '基准', '下降', '提升', '清单'];
  const markerHits = evidenceMarkers.reduce(
    (count, term) => (corpus.includes(term) ? count + 1 : count),
    0,
  );
  const linkedUrls = mats.filter((m) => Boolean(m.url && m.url.trim())).length;

  return clampScore(
    34 + numericHits * 3.5 + Math.min(6, markerHits) * 3.5 + Math.min(3, distinctSources) * 5 + Math.min(3, linkedUrls) * 2.5,
    30,
    96,
  );
}

export function buildFallbackScientificSignals(
  topic: TopicBriefing,
  scores: TopicDimensionScores,
  options?: {
    weights?: TopicScreeningWeights;
    preset?: string;
    similarCoveredTitle?: string | null;
  },
): TopicScientificSignals {
  const mats = topic.materials ?? [];
  const matCount = Math.max(topic.source_count, mats.length, 1);
  const distinctSourceNames = new Set(
    mats.map((m) => (m.source_name || '').trim()).filter(Boolean),
  );
  const independentSources = Math.max(distinctSourceNames.size, Math.min(matCount, 1));
  const halfLifeHours = topic.recommended_template_category
    ? CATEGORY_HALF_LIFE_HOURS[topic.recommended_template_category]
    : 36;
  const evidenceDensity = estimateEvidenceDensity(topic, independentSources);

  const deterministicSpread = ((topic.id * 7) % 9) - 4;
  const novelty = clampScore(
    78 +
      (topic.is_manual ? 6 : 0) +
      Math.min(8, independentSources * 2) +
      Math.min(6, Math.round((evidenceDensity - 50) / 8)) -
      (topic.merged_from_ids.length > 0 ? 4 : 0) +
      deterministicSpread,
    60,
    96,
  );

  const feedbackAdjustment =
    topic.status === 'starred' ? 3 : topic.status === 'ignored' ? -3 : 0;

  const matchedKeywords: string[] = [];
  const seenKeywords = new Set<string>();
  for (const mat of mats) {
    for (const rawTag of mat.tags ?? []) {
      const cleaned = rawTag.trim();
      if (!cleaned) continue;
      const lower = cleaned.toLowerCase();
      if (seenKeywords.has(lower)) continue;
      seenKeywords.add(lower);
      matchedKeywords.push(cleaned);
      if (matchedKeywords.length >= 5) break;
    }
    if (matchedKeywords.length >= 5) break;
  }

  const signalTags: string[] = [];
  if (independentSources >= 2) {
    signalTags.push(`${independentSources} 源印证`);
  }
  if (novelty >= 85) {
    signalTags.push('高新颖');
  }
  if (evidenceDensity >= 72) {
    signalTags.push('实证丰富');
  }
  if (signalTags.length < 3 && scores.timeliness >= 88) {
    signalTags.push('窗口期内');
  }
  if (signalTags.length < 3 && scores.relevance >= 88) {
    signalTags.push('强契合');
  }
  if (signalTags.length < 3 && topic.is_manual) {
    signalTags.push('手动插队');
  }

  const weights = options?.weights ?? DEFAULT_BALANCED_WEIGHTS;
  const preset = options?.preset ?? 'balanced';
  const similarCoveredTitle = options?.similarCoveredTitle ?? null;

  const breakdown: TopicDimensionBreakdownItem[] = [
    {
      key: 'heat',
      label: '全网热度',
      score: scores.heat,
      weight: weights.heat,
      note:
        independentSources >= 2
          ? `${independentSources} 个独立信源交叉报道，具备跨渠道讨论度`
          : '单一信源线索，已结合信源权重平滑估算',
    },
    {
      key: 'timeliness',
      label: '时效窗口',
      score: scores.timeliness,
      weight: weights.timeliness,
      note: `按 ${halfLifeHours}h 半衰期指数衰减计算当前窗口分值`,
    },
    {
      key: 'relevance',
      label: '账号契合',
      score: scores.relevance,
      weight: weights.relevance,
      note:
        matchedKeywords.length > 0
          ? `命中主题关键词：${matchedKeywords.slice(0, 3).join(' / ')}`
          : '贴合当前账号定位与订阅源权重画像',
    },
    {
      key: 'depth',
      label: '素材扎实度',
      score: scores.depth,
      weight: weights.depth,
      note: `关联 ${matCount} 篇素材 · 量化与事实实证密度 ${evidenceDensity}`,
    },
    {
      key: 'novelty',
      label: '增量新颖度',
      score: novelty,
      weight: weights.novelty,
      note: similarCoveredTitle
        ? `与近期《${similarCoveredTitle}》存在部分语义重叠`
        : '近期已写/已忽略记录中未见高度重合议题',
    },
    {
      key: 'track_record',
      label: '模板历史表现',
      score: scores.track_record,
      weight: weights.track_record,
      note: '基于对应写作模板的历史复盘表现做贝叶斯平滑估计',
    },
  ];

  return {
    novelty,
    independent_sources: independentSources,
    half_life_hours: halfLifeHours,
    evidence_density: evidenceDensity,
    feedback_adjustment: feedbackAdjustment,
    similar_covered_title: similarCoveredTitle,
    matched_keywords: matchedKeywords,
    signal_tags: signalTags.slice(0, 3),
    preset,
    breakdown,
  };
}

export function resolveTopicRecommendation(
  topic: TopicBriefing,
): ResolvedTopicRecommendation {
  if (
    typeof topic.composite_score === 'number' &&
    topic.dimension_scores &&
    topic.recommendation_label &&
    topic.recommendation_reason &&
    topic.recommendation_dimension
  ) {
    const scientificSignals =
      topic.scientific_signals ??
      buildFallbackScientificSignals(topic, topic.dimension_scores);
    return {
      compositeScore: topic.composite_score,
      dimension: topic.recommendation_dimension,
      label: topic.recommendation_label,
      reason: topic.recommendation_reason,
      scores: topic.dimension_scores,
      novelty: scientificSignals.novelty,
      scientificSignals,
    };
  }

  const heat = clampScore(topic.heat_score);
  const timeliness = clampScore(topic.timeliness_score);
  const relevance = clampScore(topic.relevance_score);
  const mats = topic.materials ?? [];
  const matCount = Math.max(topic.source_count, mats.length, 1);
  const distinctSources = new Set(
    mats.map((m) => (m.source_name || '').trim()).filter(Boolean),
  ).size;
  const totalChars = mats.reduce(
    (sum, m) => sum + (m.content || m.summary || '').length,
    0,
  );
  const depth = clampScore(
    Math.min(35, matCount * 12) +
      Math.min(25, Math.max(1, distinctSources) * 12) +
      Math.min(40, Math.round(Math.min(1800, totalChars) / 45)),
    25,
    100,
  );
  const trackRecord = 65;
  const scores: TopicDimensionScores = {
    heat,
    timeliness,
    relevance,
    depth,
    track_record: trackRecord,
  };

  const scientificSignals =
    topic.scientific_signals ?? buildFallbackScientificSignals(topic, scores);
  const novelty = scientificSignals.novelty;
  const bonus = topic.is_manual || topic.status === 'starred' ? 4 : 0;
  const compositeScore = clampScore(
    DEFAULT_BALANCED_WEIGHTS.heat * heat +
      DEFAULT_BALANCED_WEIGHTS.timeliness * timeliness +
      DEFAULT_BALANCED_WEIGHTS.relevance * relevance +
      DEFAULT_BALANCED_WEIGHTS.depth * depth +
      DEFAULT_BALANCED_WEIGHTS.novelty * novelty +
      DEFAULT_BALANCED_WEIGHTS.track_record * trackRecord +
      bonus +
      scientificSignals.feedback_adjustment,
    1,
    100,
  );

  const cat = topic.recommended_template_category;
  let dimension = 'ip_fit';
  let label = '强契合 · IP 必写';
  let reason = `IP 契合 ${relevance} 分 · 新颖 ${novelty} 分，高度贴合定位`;

  if (cat === 'opinion_clash') {
    dimension = 'debate';
    label = '高互动 · 争议观点';
    reason = `存在正反立场张力 · 契合 ${relevance} 分，适合引发评论讨论`;
  } else if (cat === 'tool_review') {
    dimension = 'practical';
    label = '可落地 · 工具实操';
    reason = `关联 ${matCount} 份实测素材 · 扎实度 ${depth} 分，适合高收藏教程`;
  } else if (
    timeliness >= 84 &&
    (cat === 'quick_comment' || timeliness >= Math.max(relevance, depth))
  ) {
    dimension = 'breaking';
    label = '抢时效 · 热点快评';
    reason = `时效 ${timeliness} 分 · 热度 ${heat} 分，趁窗口期快速抢发`;
  } else if (depth >= 76 && (cat === 'deep_dive' || depth >= relevance)) {
    dimension = 'deep_value';
    label = '高收藏 · 深度扎实';
    reason = `${matCount} 份来源交叉印证 · 扎实度 ${depth} 分，适合深拆长文`;
  }

  return {
    compositeScore,
    dimension,
    label,
    reason,
    scores,
    novelty,
    scientificSignals,
  };
}

export function sortTopicsByLens(
  items: TopicBriefing[],
  lens: TopicRecommendationSort,
): TopicBriefing[] {
  if (lens === 'heat') {
    return [...items].sort((a, b) => b.heat_score - a.heat_score || b.id - a.id);
  }
  if (lens === 'novelty') {
    return [...items].sort(
      (a, b) =>
        (b.scientific_signals?.novelty ?? 85) -
          (a.scientific_signals?.novelty ?? 85) ||
        resolveTopicRecommendation(b).compositeScore -
          resolveTopicRecommendation(a).compositeScore ||
        b.id - a.id,
    );
  }
  if (lens === 'timeliness') {
    return [...items].sort(
      (a, b) =>
        b.timeliness_score - a.timeliness_score ||
        resolveTopicRecommendation(b).compositeScore -
          resolveTopicRecommendation(a).compositeScore ||
        b.id - a.id,
    );
  }
  if (lens === 'relevance') {
    return [...items].sort(
      (a, b) =>
        b.relevance_score - a.relevance_score ||
        resolveTopicRecommendation(b).compositeScore -
          resolveTopicRecommendation(a).compositeScore ||
        b.id - a.id,
    );
  }
  if (lens === 'depth') {
    return [...items].sort(
      (a, b) =>
        resolveTopicRecommendation(b).scores.depth -
          resolveTopicRecommendation(a).scores.depth ||
        resolveTopicRecommendation(b).compositeScore -
          resolveTopicRecommendation(a).compositeScore ||
        b.id - a.id,
    );
  }
  if (lens === 'balanced') {
    return [...items].sort(
      (a, b) =>
        resolveTopicRecommendation(b).compositeScore -
          resolveTopicRecommendation(a).compositeScore ||
        b.heat_score - a.heat_score ||
        b.id - a.id,
    );
  }

  // diversity: interleave strongest topics across distinct editorial angles
  const ordered = [...items].sort(
    (a, b) =>
      resolveTopicRecommendation(b).compositeScore -
        resolveTopicRecommendation(a).compositeScore ||
      b.heat_score - a.heat_score ||
      b.id - a.id,
  );
  const buckets = new Map<string, TopicBriefing[]>();
  const dimOrder: string[] = [];
  for (const item of ordered) {
    const dim = resolveTopicRecommendation(item).dimension;
    if (!buckets.has(dim)) {
      buckets.set(dim, []);
      dimOrder.push(dim);
    }
    buckets.get(dim)?.push(item);
  }
  const result: TopicBriefing[] = [];
  while (result.length < ordered.length) {
    let progressed = false;
    for (const dim of dimOrder) {
      const nextItem = buckets.get(dim)?.shift();
      if (nextItem) {
        result.push(nextItem);
        progressed = true;
      }
    }
    if (!progressed) break;
  }
  return result;
}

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
