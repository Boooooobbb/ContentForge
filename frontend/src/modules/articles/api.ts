import type { FinalReport } from '@/shared/WritingMemory';
import { apiRequestWithFallback } from '@/shared/api';
import {
  MOCK_ARTICLES,
  MOCK_TEMPLATES,
  MOCK_TOPICS,
} from '@/shared/mockData';
import { readCachedWeeklyTarget } from '@/shared/weeklyTarget';
import type {
  Article,
  ArticleListResult,
  ArticleStatus,
  SelfRating,
  Template,
  WeeklyReviewGroup,
} from '@/shared/types';

export interface ArticleFilterParams {
  status?: ArticleStatus | '';
  templateId?: number | null;
  includeContent?: boolean;
  limit?: number;
}

export interface PublishBackfillPayload {
  memory_id?: string;
  learn_style?: boolean;
  final_body?: string;
  final_title?: string;
  expected_updated_at?: string;
  use_workspace?: boolean;
  status?: ArticleStatus;
  publish_url?: string;
  self_rating?: SelfRating | null;
  review_note?: string;
}

function enrichMockArticle(article: Article): Article {
  const topic = MOCK_TOPICS.find((t) => t.id === article.topic_id);
  const template = MOCK_TEMPLATES.find((t) => t.id === article.template_id);
  return {
    ...article,
    topic_title: article.topic_title ?? topic?.title ?? null,
    template_name: article.template_name ?? template?.name ?? null,
    template_category: article.template_category ?? template?.category ?? null,
  };
}

function buildFallbackArticleList(filters: ArticleFilterParams): ArticleListResult {
  const enrichedAll = MOCK_ARTICLES.map(enrichMockArticle);
  const publishedCount = enrichedAll.filter(
    (item) => item.status === 'published',
  ).length;

  const filtered = enrichedAll.filter((item) => {
    if (filters.status && item.status !== filters.status) {
      return false;
    }
    if (filters.templateId != null && item.template_id !== filters.templateId) {
      return false;
    }
    return true;
  });

  return {
    items: filtered,
    meta: {
      total: enrichedAll.length,
      published_count: publishedCount,
      weekly_target: readCachedWeeklyTarget(),
    },
  };
}

function buildFallbackWeeklyReview(sourceArticles?: Article[]): WeeklyReviewGroup[] {
  const articles = (sourceArticles ?? MOCK_ARTICLES)
    .map(enrichMockArticle)
    .filter((a) => a.status === 'published');

  const groupMap = new Map<string, WeeklyReviewGroup>();

  for (const article of articles) {
    const key = article.template_id != null ? String(article.template_id) : 'none';
    const matchedTemplate = MOCK_TEMPLATES.find((t) => t.id === article.template_id);

    let group = groupMap.get(key);
    if (!group) {
      group = {
        template_id: article.template_id ?? null,
        template_name:
          article.template_name ?? matchedTemplate?.name ?? '未绑定模板',
        template_category:
          article.template_category ?? matchedTemplate?.category ?? null,
        template_status: matchedTemplate?.status ?? null,
        articles: [],
        rating_summary: { good: 0, average: 0, poor: 0 },
      };
      groupMap.set(key, group);
    }

    group.articles.push(article);
    if (article.self_rating === 'good') {
      group.rating_summary.good += 1;
    } else if (article.self_rating === 'average') {
      group.rating_summary.average += 1;
    } else if (article.self_rating === 'poor') {
      group.rating_summary.poor += 1;
    }
  }

  return Array.from(groupMap.values());
}

export async function fetchArticlesList(
  filters: ArticleFilterParams = {},
): Promise<{ data: ArticleListResult; fromMock: boolean }> {
  const search = new URLSearchParams();
  if (filters.status) {
    search.set('status', filters.status);
  }
  if (filters.templateId != null) {
    search.set('template_id', String(filters.templateId));
  }
  if (filters.limit != null) {
    search.set('limit', String(filters.limit));
  }
  search.set('include_content', filters.includeContent === true ? 'true' : 'false');
  const qs = search.toString();
  const path = qs ? `/articles?${qs}` : '/articles';
  return apiRequestWithFallback<ArticleListResult>(path, () =>
    buildFallbackArticleList(filters),
  );
}

export async function fetchTemplatesForFilter(): Promise<{
  data: Template[];
  fromMock: boolean;
}> {
  return apiRequestWithFallback<Template[]>('/templates', () => MOCK_TEMPLATES);
}

export async function fetchWeeklyReview(
  fallbackArticles?: Article[],
): Promise<{ data: WeeklyReviewGroup[]; fromMock: boolean }> {
  return apiRequestWithFallback<WeeklyReviewGroup[]>(
    '/articles/weekly-review?include_content=false',
    () => buildFallbackWeeklyReview(fallbackArticles),
  );
}

export async function backfillArticlePublish(
  articleId: number,
  payload: PublishBackfillPayload,
  existingArticle: Article,
): Promise<{ data: Article & {writing_report?: FinalReport}; fromMock: boolean }> {
  return apiRequestWithFallback<Article>(
    `/articles/${articleId}/publish`,
    () => ({
      ...existingArticle,
      status: payload.status ?? existingArticle.status,
      publish_url:
        payload.publish_url !== undefined
          ? payload.publish_url
          : existingArticle.publish_url,
      self_rating:
        payload.self_rating !== undefined
          ? payload.self_rating
          : existingArticle.self_rating,
      review_note:
        payload.review_note !== undefined
          ? payload.review_note
          : existingArticle.review_note,
      updated_at: new Date().toISOString(),
    }),
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}
