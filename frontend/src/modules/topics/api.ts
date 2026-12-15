import { requestData } from '@/shared/api';
import type {
  Article,
  ArticleListResult,
  ManualMaterialResult,
  ManualTopicPayload,
  Template,
  TopicBriefing,
  TopicStatus,
} from '@/shared/types';
import {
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

export async function listTopics(params?: {
  status?: TopicStatus | 'all';
  date?: string;
  sortBy?: TopicRecommendationSort | 'recent';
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

export function fetchRankedTopics(refresh = false): Promise<ApiResult<TopicBriefing[]>> {
  return requestData<TopicBriefing[]>('/topics/cluster', {
    method: 'POST',
    body: JSON.stringify({ refresh }),
  });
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
