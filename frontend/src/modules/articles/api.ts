import type { FinalReport } from '@/shared/WritingMemory';
import { requestData } from '@/shared/api';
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

export async function fetchArticlesList(
  filters: ArticleFilterParams = {},
): Promise<{ data: ArticleListResult }> {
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
  return requestData<ArticleListResult>(path);
}

export function deleteArticle(article: Article) {
  const query = new URLSearchParams({ expected_updated_at: article.updated_at });
  return requestData<{ deleted: boolean; id: number }>('/articles/' + article.id + '?' + query, {
    method: 'DELETE',
  });
}

export async function fetchTemplatesForFilter(): Promise<{
  data: Template[];
}> {
  return requestData<Template[]>('/templates');
}

export async function fetchWeeklyReview(): Promise<{ data: WeeklyReviewGroup[] }> {
  return requestData<WeeklyReviewGroup[]>(
    '/articles/weekly-review?include_content=false');
}

export async function backfillArticlePublish(
  articleId: number,
  payload: PublishBackfillPayload
): Promise<{ data: Article & {writing_report?: FinalReport} }> {
  return requestData<Article>(
    `/articles/${articleId}/publish`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}
