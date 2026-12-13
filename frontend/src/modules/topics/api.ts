import { apiRequest, apiRequestWithFallback } from '@/shared/api';
import {
  MOCK_ARTICLES,
  MOCK_MATERIALS,
  MOCK_TEMPLATES,
  MOCK_TOPICS,
} from '@/shared/mockData';
import type {
  Article,
  ArticleListResult,
  ManualMaterialResult,
  ManualTopicPayload,
  Template,
  TopicBriefing,
  TopicScreeningStrategy,
  TopicScreeningWeights,
  TopicStatus,
  TopicStrategyPreset,
  TopicStrategyState,
} from '@/shared/types';
import {
  buildFallbackScientificSignals,
  DEFAULT_BALANCED_WEIGHTS,
  detectUrlInInput,
  extractIdeaTitle,
  resolveTopicRecommendation,
  sortTopicsByLens,
  type TopicRecommendationSort,
} from './utils';
import { readCachedWeeklyTarget } from '@/shared/weeklyTarget';

export interface ApiResult<T> {
  data: T;
  fromMock: boolean;
}

export interface TopicUpdatePayload {
  status?: TopicStatus;
  title?: string;
  one_line_summary?: string;
  why_worth_writing?: string;
  recommended_template_id?: number | null;
}

export interface TopicMergePayload {
  source_topic_id: number;
  target_topic_id: number;
  merged_title?: string;
  merged_summary?: string;
}

export type HeroSubmitMode = 'studio' | 'pool';

export interface HeroSubmitResult {
  mode: HeroSubmitMode;
  createdTopicId: number | null;
  title: string;
  fromMock: boolean;
  wasUrl: boolean;
}

export interface SyncClusterResult {
  topics: TopicBriefing[];
  fetchedInserted: number;
  fromMock: boolean;
}

export const DEFAULT_TOPIC_STRATEGY_PRESETS: TopicStrategyPreset[] = [
  {
    id: 'balanced',
    label: '均衡日更',
    description: '兼顾热点传播、时效窗口、账号契合与增量新颖度，适合稳定的每日更新节奏。',
    weights: {
      heat: 0.22,
      timeliness: 0.2,
      relevance: 0.22,
      depth: 0.14,
      novelty: 0.14,
      track_record: 0.08,
    },
  },
  {
    id: 'breaking',
    label: '热点抢发',
    description: '放大时效衰减与全网讨论权重，优先捕捉突发新闻与 18 小时窗口内的快评机会。',
    weights: {
      heat: 0.26,
      timeliness: 0.34,
      relevance: 0.16,
      depth: 0.08,
      novelty: 0.12,
      track_record: 0.04,
    },
  },
  {
    id: 'deep',
    label: '深度原创',
    description: '重仓素材扎实度、账号契合与增量新颖度，降低短时效扰动，适合高收藏深度拆解。',
    weights: {
      heat: 0.16,
      timeliness: 0.1,
      relevance: 0.24,
      depth: 0.28,
      novelty: 0.14,
      track_record: 0.08,
    },
  },
  {
    id: 'practical',
    label: '工具实操',
    description: '聚焦强契合、实证丰富且历史复盘稳定的工作流实测与可落地教程型选题。',
    weights: {
      heat: 0.16,
      timeliness: 0.16,
      relevance: 0.24,
      depth: 0.22,
      novelty: 0.12,
      track_record: 0.1,
    },
  },
];

export const DEFAULT_TOPIC_SCREENING_STRATEGY: TopicScreeningStrategy = {
  preset: 'balanced',
  window_hours: 48,
  max_daily_topics: 4,
  per_source_cap: 8,
  min_material_chars: 40,
  novelty_lookback_days: 7,
  focus_keywords: [],
  mute_keywords: [],
  weights: { ...DEFAULT_BALANCED_WEIGHTS },
};

let mockTopicsStore: TopicBriefing[] | null = null;
let mockStrategyStore: TopicStrategyState | null = null;

function normalizeKeywordList(items: string[] | undefined): string[] {
  if (!Array.isArray(items)) return [];
  const seen = new Set<string>();
  const cleaned: string[] = [];
  for (const raw of items) {
    const token = raw.trim();
    if (!token) continue;
    const key = token.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    cleaned.push(token);
  }
  return cleaned;
}

function normalizeWeights(weights: TopicScreeningWeights): TopicScreeningWeights {
  const keys: Array<keyof TopicScreeningWeights> = [
    'heat',
    'timeliness',
    'relevance',
    'depth',
    'novelty',
    'track_record',
  ];
  const rawSum = keys.reduce((acc, k) => acc + Math.max(0, Number(weights[k]) || 0), 0);
  if (rawSum <= 0) {
    return { ...DEFAULT_BALANCED_WEIGHTS };
  }
  return {
    heat: Number((Math.max(0, weights.heat) / rawSum).toFixed(4)),
    timeliness: Number((Math.max(0, weights.timeliness) / rawSum).toFixed(4)),
    relevance: Number((Math.max(0, weights.relevance) / rawSum).toFixed(4)),
    depth: Number((Math.max(0, weights.depth) / rawSum).toFixed(4)),
    novelty: Number((Math.max(0, weights.novelty) / rawSum).toFixed(4)),
    track_record: Number((Math.max(0, weights.track_record) / rawSum).toFixed(4)),
  };
}

function getMockStrategyStore(): TopicStrategyState {
  if (!mockStrategyStore) {
    mockStrategyStore = {
      strategy: {
        ...DEFAULT_TOPIC_SCREENING_STRATEGY,
        focus_keywords: ['Agent', 'MCP', '工作流', '开源'],
        mute_keywords: ['招聘', '广告', '抽奖'],
        weights: { ...DEFAULT_BALANCED_WEIGHTS },
      },
      presets: DEFAULT_TOPIC_STRATEGY_PRESETS.map((preset) => ({
        ...preset,
        weights: { ...preset.weights },
      })),
      feedback_profile: {
        positive_terms: ['MCP', 'Agent', '工作流', '实测', '开源'],
        negative_terms: ['通稿', '融资快讯', '发布会预告'],
        starred_count: 6,
        ignored_count: 4,
      },
      last_run: {
        ran_at: new Date().toISOString(),
        preset: 'balanced',
        scanned: 42,
        in_window: 31,
        filtered_low_quality: 4,
        filtered_muted: 3,
        filtered_duplicate: 6,
        filtered_source_cap: 2,
        kept_for_clustering: 16,
        pregroups_count: 7,
        llm_clusters: 5,
        deduped_against_today: 1,
        created_topics: 4,
        used_fallback_window: false,
      },
    };
  }
  return mockStrategyStore;
}

function cloneStrategyState(state: TopicStrategyState): TopicStrategyState {
  return {
    strategy: {
      ...state.strategy,
      focus_keywords: [...state.strategy.focus_keywords],
      mute_keywords: [...state.strategy.mute_keywords],
      weights: { ...state.strategy.weights },
    },
    presets: state.presets.map((preset) => ({
      ...preset,
      weights: { ...preset.weights },
    })),
    feedback_profile: {
      ...state.feedback_profile,
      positive_terms: [...state.feedback_profile.positive_terms],
      negative_terms: [...state.feedback_profile.negative_terms],
    },
    last_run: state.last_run ? { ...state.last_run } : null,
  };
}

function enrichMockTopic(
  topic: TopicBriefing,
  strategyOverride?: TopicScreeningStrategy,
): TopicBriefing {
  const activeStrategy = strategyOverride ?? getMockStrategyStore().strategy;
  const matchedTpl = MOCK_TEMPLATES.find(
    (tpl) => tpl.id === topic.recommended_template_id,
  );
  const withTpl: TopicBriefing = {
    ...topic,
    recommended_template_category:
      topic.recommended_template_category ?? matchedTpl?.category ?? null,
    merged_from_ids: [...topic.merged_from_ids],
    materials: topic.materials.map((mat) => ({ ...mat, tags: [...mat.tags] })),
  };
  const baseRec = resolveTopicRecommendation({
    ...withTpl,
    composite_score: undefined,
    scientific_signals: undefined,
  });
  const signals = buildFallbackScientificSignals(withTpl, baseRec.scores, {
    weights: activeStrategy.weights,
    preset: activeStrategy.preset,
    similarCoveredTitle: topic.scientific_signals?.similar_covered_title ?? null,
  });
  const bonus = withTpl.is_manual || withTpl.status === 'starred' ? 4 : 0;
  const weightedComposite = Math.max(
    1,
    Math.min(
      100,
      Math.round(
        activeStrategy.weights.heat * baseRec.scores.heat +
          activeStrategy.weights.timeliness * baseRec.scores.timeliness +
          activeStrategy.weights.relevance * baseRec.scores.relevance +
          activeStrategy.weights.depth * baseRec.scores.depth +
          activeStrategy.weights.novelty * signals.novelty +
          activeStrategy.weights.track_record * baseRec.scores.track_record +
          bonus +
          signals.feedback_adjustment,
      ),
    ),
  );
  return {
    ...withTpl,
    composite_score: weightedComposite,
    recommendation_dimension: withTpl.recommendation_dimension ?? baseRec.dimension,
    recommendation_label: withTpl.recommendation_label ?? baseRec.label,
    recommendation_reason: withTpl.recommendation_reason ?? baseRec.reason,
    dimension_scores: baseRec.scores,
    scientific_signals: signals,
  };
}

function getMockTopics(): TopicBriefing[] {
  if (!mockTopicsStore) {
    const activeStrategy = getMockStrategyStore().strategy;
    mockTopicsStore = MOCK_TOPICS.map((item) => enrichMockTopic(item, activeStrategy));
  }
  return mockTopicsStore;
}

function nextTopicId(items: ReadonlyArray<TopicBriefing>): number {
  return items.reduce((max, item) => Math.max(max, item.id), 0) + 1;
}

export async function listTopics(params?: {
  status?: TopicStatus | 'all';
  date?: string;
  sortBy?: TopicRecommendationSort;
  includeContent?: boolean;
  lite?: boolean;
}): Promise<ApiResult<TopicBriefing[]>> {
  const search = new URLSearchParams();
  if (params?.status && params.status !== 'all') {
    search.set('status', params.status);
  }
  if (params?.date) {
    search.set('date', params.date);
  }
  if (params?.sortBy) {
    search.set('sort_by', params.sortBy);
  }
  if (params?.lite) {
    search.set('lite', 'true');
  } else {
    search.set('include_content', params?.includeContent === true ? 'true' : 'false');
  }
  const queryStr = search.toString();
  const path = queryStr ? `/topics?${queryStr}` : '/topics';

  return apiRequestWithFallback<TopicBriefing[]>(path, () => {
    const list = getMockTopics().filter((item) => {
      if (params?.status && params.status !== 'all' && item.status !== params.status) {
        return false;
      }
      if (params?.date && item.briefing_date !== params.date) {
        return false;
      }
      return true;
    });
    return sortTopicsByLens(list, params?.sortBy ?? 'heat');
  });
}

export async function fetchLatestDraft(): Promise<ApiResult<Article | null>> {
  const res = await apiRequestWithFallback<ArticleListResult>(
    '/articles?status=draft&limit=1&include_content=false',
    () => {
      const drafts = MOCK_ARTICLES.filter((item) => item.status === 'draft');
      return {
        items: drafts,
        meta: {
          total: drafts.length,
          published_count: MOCK_ARTICLES.filter((a) => a.status === 'published').length,
          weekly_target: readCachedWeeklyTarget(),
        },
      };
    },
  );
  const sorted = [...res.data.items].sort(
    (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
  );
  return {
    data: sorted[0] ?? null,
    fromMock: res.fromMock,
  };
}

export async function clusterTodayTopics(): Promise<ApiResult<TopicBriefing[]>> {
  return apiRequestWithFallback<TopicBriefing[]>(
    '/topics/cluster',
    () => {
      const store = getMockTopics();
      const now = new Date().toISOString();
      const today = now.slice(0, 10);
      const firstTemplate = MOCK_TEMPLATES.find((t) => t.status === 'active') ?? MOCK_TEMPLATES[0];
      const sampleMaterials = MOCK_MATERIALS.slice(0, 2);

      const generated: TopicBriefing = enrichMockTopic(
        {
          id: nextTopicId(store),
          title: 'AI 编程助手进入团队规范化治理：从“个人提效”转向“代码评审防线”',
          one_line_summary:
            '多家研发团队披露 AI 生成代码量突破 40%，真正瓶颈已转移到架构边界与 Review 规范。',
          why_worth_writing:
            '直击技术管理者与一线开发者最真实的痛点，既有海外案例数据又有实操清单，适合输出高收藏深度文章。',
          source_count: Math.max(sampleMaterials.length, 2),
          heat_score: 91,
          timeliness_score: 94,
          relevance_score: 93,
          recommended_template_id: firstTemplate?.id ?? null,
          recommended_template_name: firstTemplate?.name ?? '深度拆解',
          status: 'pending',
          is_manual: false,
          merged_from_ids: [],
          briefing_date: today,
          materials: sampleMaterials,
          created_at: now,
          updated_at: now,
        },
        getMockStrategyStore().strategy,
      );
      store.unshift(generated);
      const strategyStore = getMockStrategyStore();
      strategyStore.last_run = {
        ran_at: now,
        preset: strategyStore.strategy.preset,
        scanned: 46,
        in_window: 34,
        filtered_low_quality: 5,
        filtered_muted: 3,
        filtered_duplicate: 7,
        filtered_source_cap: 2,
        kept_for_clustering: 17,
        pregroups_count: 8,
        llm_clusters: Math.min(strategyStore.strategy.max_daily_topics, 5),
        deduped_against_today: 1,
        created_topics: 1,
        used_fallback_window: false,
      };
      return [generated];
    },
    {
      method: 'POST',
    },
  );
}

export async function syncDueAndCluster(): Promise<SyncClusterResult> {
  let fetchedInserted = 0;
  try {
    const fetchRes = await apiRequest<{ inserted_count?: number }>('/sources/fetch-due', {
      method: 'POST',
    });
    fetchedInserted = typeof fetchRes.inserted_count === 'number' ? fetchRes.inserted_count : 0;
  } catch {
    // Gracefully continue clustering even if due-source sync is offline or partial.
  }
  const clusterRes = await clusterTodayTopics();
  return {
    topics: clusterRes.data,
    fetchedInserted,
    fromMock: clusterRes.fromMock,
  };
}

export async function createManualTopic(
  payload: ManualTopicPayload,
): Promise<ApiResult<TopicBriefing>> {
  return apiRequestWithFallback<TopicBriefing>(
    '/topics/manual',
    () => {
      const store = getMockTopics();
      const now = new Date().toISOString();
      const today = now.slice(0, 10);
      const matchedTemplate = MOCK_TEMPLATES.find((t) => t.id === payload.recommended_template_id);
      const createdId = nextTopicId(store);
      const summary =
        payload.one_line_summary && payload.one_line_summary.trim()
          ? payload.one_line_summary.trim()
          : payload.content.trim().slice(0, 100) || '手动插队热点选题，已附原始素材。';
      const whyWorth =
        payload.why_worth_writing && payload.why_worth_writing.trim()
          ? payload.why_worth_writing.trim()
          : '人工识别突发热点，通过快捷入口直接进入写作工作台。';

      const created: TopicBriefing = {
        id: createdId,
        title: payload.title.trim(),
        one_line_summary: summary,
        why_worth_writing: whyWorth,
        source_count: 1,
        heat_score: 88,
        timeliness_score: 98,
        relevance_score: 92,
        recommended_template_id: payload.recommended_template_id ?? matchedTemplate?.id ?? null,
        recommended_template_name: matchedTemplate?.name ?? null,
        status: 'selected',
        is_manual: true,
        merged_from_ids: [],
        briefing_date: today,
        materials: [
          {
            id: 9000 + createdId,
            source_id: null,
            title: payload.title.trim(),
            url: payload.url.trim(),
            summary,
            content: payload.content.trim(),
            source_name: '首页快捷录入',
            tags: ['灵感速记'],
            published_at: now,
            fetched_at: now,
            is_manual: true,
          },
        ],
        created_at: now,
        updated_at: now,
      };
      store.unshift(created);
      return created;
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function submitHeroInput(params: {
  text: string;
  mode: HeroSubmitMode;
  recommendedTemplateId: number | null;
}): Promise<HeroSubmitResult> {
  const trimmed = params.text.trim();
  const { url, remainder } = detectUrlInInput(trimmed);

  if (url) {
    const manualRes = await apiRequestWithFallback<ManualMaterialResult>(
      '/sources/materials/manual',
      () => {
        const now = new Date().toISOString();
        const fallbackTitle = remainder
          ? extractIdeaTitle(remainder)
          : `来自 ${url.replace(/^https?:\/\//i, '').split('/')[0]} 的链接素材`;
        let createdTopicId: number | null = null;
        if (params.mode === 'studio') {
          const store = getMockTopics();
          createdTopicId = nextTopicId(store);
          const matchedTemplate = MOCK_TEMPLATES.find(
            (t) => t.id === params.recommendedTemplateId,
          );
          store.unshift({
            id: createdTopicId,
            title: fallbackTitle,
            one_line_summary: remainder || `已从链接 ${url} 自动提取核心信息。`,
            why_worth_writing: '通过首页快捷链接入口直接建题写作。',
            source_count: 1,
            heat_score: 88,
            timeliness_score: 96,
            relevance_score: 90,
            recommended_template_id: params.recommendedTemplateId,
            recommended_template_name: matchedTemplate?.name ?? null,
            status: 'selected',
            is_manual: true,
            merged_from_ids: [],
            briefing_date: now.slice(0, 10),
            materials: [
              {
                id: 9500 + createdTopicId,
                source_id: null,
                title: fallbackTitle,
                url,
                summary: remainder || fallbackTitle,
                content: remainder || `原始链接：${url}`,
                source_name: '首页链接速递',
                tags: ['首页速记'],
                published_at: now,
                fetched_at: now,
                is_manual: true,
              },
            ],
            created_at: now,
            updated_at: now,
          });
        }
        return {
          material: {
            id: Date.now(),
            source_id: null,
            title: fallbackTitle,
            url,
            summary: remainder || fallbackTitle,
            content: remainder || `原始链接：${url}`,
            source_name: '首页链接速递',
            tags: ['首页速记'],
            published_at: now,
            fetched_at: now,
            is_manual: true,
          },
          created_topic_id: createdTopicId,
        };
      },
      {
        method: 'POST',
        body: JSON.stringify({
          title: '',
          url,
          content: remainder,
          create_topic_directly: params.mode === 'studio',
        }),
      },
    );

    const createdTopicId = manualRes.data.created_topic_id;
    if (
      params.mode === 'studio' &&
      createdTopicId !== null &&
      params.recommendedTemplateId !== null
    ) {
      try {
        await updateTopic(createdTopicId, {
          recommended_template_id: params.recommendedTemplateId,
        });
      } catch {
        // Non-blocking template pre-selection.
      }
    }

    return {
      mode: params.mode,
      createdTopicId,
      title: manualRes.data.material.title || url,
      fromMock: manualRes.fromMock,
      wasUrl: true,
    };
  }

  const title = extractIdeaTitle(trimmed);
  if (params.mode === 'studio') {
    const topicRes = await createManualTopic({
      title,
      url: '',
      content: trimmed,
      one_line_summary: trimmed.slice(0, 120),
      recommended_template_id: params.recommendedTemplateId,
    });
    return {
      mode: 'studio',
      createdTopicId: topicRes.data.id,
      title: topicRes.data.title,
      fromMock: topicRes.fromMock,
      wasUrl: false,
    };
  }

  const poolRes = await apiRequestWithFallback<ManualMaterialResult>(
    '/sources/materials/manual',
    () => {
      const now = new Date().toISOString();
      return {
        material: {
          id: Date.now(),
          source_id: null,
          title,
          url: '',
          summary: trimmed.slice(0, 120),
          content: trimmed,
          source_name: '首页灵感速记',
          tags: ['灵感速记'],
          published_at: now,
          fetched_at: now,
          is_manual: true,
        },
        created_topic_id: null,
      };
    },
    {
      method: 'POST',
      body: JSON.stringify({
        title,
        url: '',
        content: trimmed,
        summary: trimmed.slice(0, 120),
        source_name: '首页灵感速记',
        tags: ['灵感速记'],
        create_topic_directly: false,
      }),
    },
  );

  return {
    mode: 'pool',
    createdTopicId: null,
    title: poolRes.data.material.title || title,
    fromMock: poolRes.fromMock,
    wasUrl: false,
  };
}

export async function updateTopic(
  topicId: number,
  payload: TopicUpdatePayload,
): Promise<ApiResult<TopicBriefing>> {
  return apiRequestWithFallback<TopicBriefing>(
    `/topics/${topicId}`,
    () => {
      const store = getMockTopics();
      const target = store.find((item) => item.id === topicId);
      if (!target) {
        throw new Error(`未找到 ID 为 ${topicId} 的选题简报`);
      }
      const prevStatus = target.status;
      if (payload.status !== undefined) target.status = payload.status;
      if (payload.title !== undefined) target.title = payload.title;
      if (payload.one_line_summary !== undefined) {
        target.one_line_summary = payload.one_line_summary;
      }
      if (payload.why_worth_writing !== undefined) {
        target.why_worth_writing = payload.why_worth_writing;
      }
      if (payload.recommended_template_id !== undefined) {
        target.recommended_template_id = payload.recommended_template_id;
        const tpl = MOCK_TEMPLATES.find((item) => item.id === payload.recommended_template_id);
        target.recommended_template_name = tpl?.name ?? null;
      }
      target.updated_at = new Date().toISOString();

      if (payload.status !== undefined && payload.status !== prevStatus) {
        const strategyStore = getMockStrategyStore();
        if (prevStatus === 'starred') {
          strategyStore.feedback_profile.starred_count = Math.max(
            0,
            strategyStore.feedback_profile.starred_count - 1,
          );
        }
        if (prevStatus === 'ignored') {
          strategyStore.feedback_profile.ignored_count = Math.max(
            0,
            strategyStore.feedback_profile.ignored_count - 1,
          );
        }
        if (payload.status === 'starred') {
          strategyStore.feedback_profile.starred_count += 1;
        }
        if (payload.status === 'ignored') {
          strategyStore.feedback_profile.ignored_count += 1;
        }
        const refreshed = enrichMockTopic(target, strategyStore.strategy);
        Object.assign(target, refreshed);
      }

      return { ...target, materials: [...target.materials] };
    },
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}

export async function mergeTopics(payload: TopicMergePayload): Promise<ApiResult<TopicBriefing>> {
  return apiRequestWithFallback<TopicBriefing>(
    '/topics/merge',
    () => {
      const store = getMockTopics();
      const source = store.find((item) => item.id === payload.source_topic_id);
      const target = store.find((item) => item.id === payload.target_topic_id);
      if (!source || !target) {
        throw new Error('请选择两条有效的简报进行合并');
      }

      const existingIds = new Set(target.materials.map((m) => m.id));
      for (const mat of source.materials) {
        if (!existingIds.has(mat.id)) {
          target.materials.push(mat);
          existingIds.add(mat.id);
        }
      }
      target.source_count = target.materials.length;
      if (payload.merged_title && payload.merged_title.trim()) {
        target.title = payload.merged_title.trim();
      }
      if (payload.merged_summary && payload.merged_summary.trim()) {
        target.one_line_summary = payload.merged_summary.trim();
      }
      if (!target.merged_from_ids.includes(source.id)) {
        target.merged_from_ids = [...target.merged_from_ids, source.id];
      }
      target.heat_score = Math.min(100, Math.max(target.heat_score, source.heat_score) + 3);
      target.updated_at = new Date().toISOString();

      source.status = 'ignored';
      source.updated_at = new Date().toISOString();

      return { ...target, materials: [...target.materials] };
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function listActiveTemplates(): Promise<ApiResult<Template[]>> {
  return apiRequestWithFallback<Template[]>('/templates?status=active', () =>
    MOCK_TEMPLATES.filter((item) => item.status === 'active'),
  );
}

export async function getTopicStrategy(): Promise<ApiResult<TopicStrategyState>> {
  return apiRequestWithFallback<TopicStrategyState>('/topics/strategy', () =>
    cloneStrategyState(getMockStrategyStore()),
  );
}

export async function updateTopicStrategy(
  patch: Partial<TopicScreeningStrategy>,
): Promise<ApiResult<TopicStrategyState>> {
  return apiRequestWithFallback<TopicStrategyState>(
    '/topics/strategy',
    () => {
      const store = getMockStrategyStore();
      const nextStrategy: TopicScreeningStrategy = {
        ...store.strategy,
        focus_keywords: [...store.strategy.focus_keywords],
        mute_keywords: [...store.strategy.mute_keywords],
        weights: { ...store.strategy.weights },
      };

      if (typeof patch.preset === 'string' && patch.preset.trim()) {
        const matchedPreset = store.presets.find((item) => item.id === patch.preset);
        nextStrategy.preset = matchedPreset ? matchedPreset.id : patch.preset.trim();
        if (matchedPreset && !patch.weights) {
          nextStrategy.weights = { ...matchedPreset.weights };
        }
      }
      if (typeof patch.window_hours === 'number' && Number.isFinite(patch.window_hours)) {
        nextStrategy.window_hours = Math.max(6, Math.min(168, Math.round(patch.window_hours)));
      }
      if (
        typeof patch.max_daily_topics === 'number' &&
        Number.isFinite(patch.max_daily_topics)
      ) {
        nextStrategy.max_daily_topics = Math.max(
          1,
          Math.min(10, Math.round(patch.max_daily_topics)),
        );
      }
      if (
        typeof patch.per_source_cap === 'number' &&
        Number.isFinite(patch.per_source_cap)
      ) {
        nextStrategy.per_source_cap = Math.max(
          1,
          Math.min(50, Math.round(patch.per_source_cap)),
        );
      }
      if (
        typeof patch.min_material_chars === 'number' &&
        Number.isFinite(patch.min_material_chars)
      ) {
        nextStrategy.min_material_chars = Math.max(
          0,
          Math.min(500, Math.round(patch.min_material_chars)),
        );
      }
      if (
        typeof patch.novelty_lookback_days === 'number' &&
        Number.isFinite(patch.novelty_lookback_days)
      ) {
        nextStrategy.novelty_lookback_days = Math.max(
          1,
          Math.min(30, Math.round(patch.novelty_lookback_days)),
        );
      }
      if (patch.focus_keywords !== undefined) {
        nextStrategy.focus_keywords = normalizeKeywordList(patch.focus_keywords);
      }
      if (patch.mute_keywords !== undefined) {
        nextStrategy.mute_keywords = normalizeKeywordList(patch.mute_keywords);
      }
      if (patch.weights) {
        nextStrategy.weights = normalizeWeights(patch.weights);
      }

      store.strategy = nextStrategy;

      if (mockTopicsStore) {
        mockTopicsStore = mockTopicsStore.map((item) =>
          enrichMockTopic(item, nextStrategy),
        );
      }

      return cloneStrategyState(store);
    },
    {
      method: 'PUT',
      body: JSON.stringify(patch),
    },
  );
}
