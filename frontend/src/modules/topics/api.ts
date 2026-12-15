import { apiRequest, requestData } from '@/shared/api';
import type {
  Article,
  ArticleListResult,
  ManualMaterialResult,
  ManualTopicPayload,
  Template,
  TopicBriefing,
  TopicScreeningStrategy,
  TopicStatus,
  TopicStrategyPreset,
  TopicStrategyState,
} from '@/shared/types';
import {
  DEFAULT_BALANCED_WEIGHTS,
  detectUrlInInput,
  extractIdeaTitle,
  type TopicRecommendationSort,
} from './utils';

export interface ApiResult<T> {
  data: T;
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

  wasUrl: boolean;
}

export interface SyncClusterResult {
  topics: TopicBriefing[];
  fetchedInserted: number;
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

  return requestData<TopicBriefing[]>(path);
}

export async function fetchLatestDraft(): Promise<ApiResult<Article | null>> {
  const res = await requestData<ArticleListResult>(
    '/articles?status=draft&limit=1&include_content=false');
  const sorted = [...res.data.items].sort(
    (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
  );
  return {
    data: sorted[0] ?? null,
  };
}

export async function clusterTodayTopics(): Promise<ApiResult<TopicBriefing[]>> {
  return requestData<TopicBriefing[]>(
    '/topics/cluster', {
      method: 'POST',
    },
  );
}

export async function syncDueAndCluster(): Promise<SyncClusterResult> {
  const fetchRes = await apiRequest<{ inserted_count?: number }>('/sources/fetch-due', {
    method: 'POST',
  });
  const fetchedInserted = fetchRes.inserted_count ?? 0;
  const clusterRes = await clusterTodayTopics();
  return {
    topics: clusterRes.data,
    fetchedInserted,
  };
}

export async function createManualTopic(
  payload: ManualTopicPayload,
): Promise<ApiResult<TopicBriefing>> {
  return requestData<TopicBriefing>(
    '/topics/manual', {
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
    const manualRes = await requestData<ManualMaterialResult>(
      '/sources/materials/manual', {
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
      wasUrl: false,
    };
  }

  const poolRes = await requestData<ManualMaterialResult>(
    '/sources/materials/manual', {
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
    wasUrl: false,
  };
}

export async function updateTopic(
  topicId: number,
  payload: TopicUpdatePayload,
): Promise<ApiResult<TopicBriefing>> {
  return requestData<TopicBriefing>(
    `/topics/${topicId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}

export async function mergeTopics(payload: TopicMergePayload): Promise<ApiResult<TopicBriefing>> {
  return requestData<TopicBriefing>(
    '/topics/merge', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function listActiveTemplates(): Promise<ApiResult<Template[]>> {
  return requestData<Template[]>('/templates?status=active');
}

export async function getTopicStrategy(): Promise<ApiResult<TopicStrategyState>> {
  return requestData<TopicStrategyState>('/topics/strategy');
}

export async function updateTopicStrategy(
  patch: Partial<TopicScreeningStrategy>,
): Promise<ApiResult<TopicStrategyState>> {
  return requestData<TopicStrategyState>(
    '/topics/strategy', {
      method: 'PUT',
      body: JSON.stringify(patch),
    },
  );
}
