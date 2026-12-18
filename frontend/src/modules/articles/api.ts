import { requestData } from '@/shared/api';
import type {
  Article,
  ArticleListResult,
  ArticleStatus,
  SelfRating,
  Template,
} from '@/shared/types';

export interface ArticleFilterParams {
  status?: ArticleStatus | '';
  templateId?: number | null;
  includeContent?: boolean;
  limit?: number;
}

export interface FinalState {
  updated_at: string;
  original: { label: string; title: string; content_markdown: string } | null;
  final: {
    title: string;
    body: string;
    generation: number;
    changes: {
      added_lines?: number;
      removed_lines?: number;
      before_length?: number;
      after_length?: number;
      title_changed?: boolean;
    };
  } | null;
}

export interface PublishBackfillPayload {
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

export async function backfillArticlePublish(
  articleId: number,
  payload: PublishBackfillPayload
): Promise<{ data: Article }> {
  return requestData<Article>(
    `/articles/${articleId}/publish`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}
