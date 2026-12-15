import { requestData } from '@/shared/api';
import type {
  Article,
  SeedPresetsResult,
  Template,
  TemplateCategory,
  TemplateDeconstructRequest,
  TemplateDeconstructResult,
  TemplateExtractRequest,
  TemplateExtractResult,
  TemplatePayload,
  TemplateStatus,
  TopicBriefing,
  TrialPreviewResult,
} from '@/shared/types';

export interface ApiResult<T> {
  data: T;
}

export async function listTemplates(params?: {
  category?: TemplateCategory | 'all';
  status?: TemplateStatus | 'all';
}): Promise<ApiResult<Template[]>> {
  const search = new URLSearchParams();
  if (params?.category && params.category !== 'all') {
    search.set('category', params.category);
  }
  if (params?.status && params.status !== 'all') {
    search.set('status', params.status);
  }
  const queryStr = search.toString();
  const path = queryStr ? `/templates?${queryStr}` : '/templates';

  return requestData<Template[]>(path);
}

export async function createTemplate(payload: TemplatePayload): Promise<ApiResult<Template>> {
  return requestData<Template>(
    '/templates', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateTemplate(
  templateId: number,
  payload: TemplatePayload,
): Promise<ApiResult<Template>> {
  return requestData<Template>(
    `/templates/${templateId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateTemplateStatus(
  templateId: number,
  status: TemplateStatus,
): Promise<ApiResult<Template>> {
  return requestData<Template>(
    `/templates/${templateId}/status`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    },
  );
}

export async function deleteTemplate(templateId: number): Promise<ApiResult<{ deleted: boolean }>> {
  return requestData<{ deleted: boolean }>(
    `/templates/${templateId}`, {
      method: 'DELETE',
    },
  );
}

export async function extractTemplateFromSamples(
  payload: TemplateExtractRequest,
): Promise<ApiResult<TemplateExtractResult>> {
  return requestData<TemplateExtractResult>(
    '/templates/extract', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function runTemplateTrialPreview(
  templateId: number,
  topicId: number,
): Promise<ApiResult<TrialPreviewResult>> {
  return requestData<TrialPreviewResult>(
    `/templates/${templateId}/trial-preview`, {
      method: 'POST',
      body: JSON.stringify({ topic_id: topicId }),
    },
  );
}

export async function listTopicsForTrial(): Promise<ApiResult<TopicBriefing[]>> {
  return requestData<TopicBriefing[]>('/topics?lite=true');
}

export async function fetchArticleById(articleId: number): Promise<ApiResult<Article | null>> {
  return requestData<Article | null>(`/articles/${articleId}`);
}

export async function deconstructTemplateFromUrl(
  payload: TemplateDeconstructRequest,
): Promise<ApiResult<TemplateDeconstructResult>> {
  return requestData<TemplateDeconstructResult>(
    '/templates/deconstruct-url', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function seedPresetTemplates(): Promise<ApiResult<SeedPresetsResult>> {
  return requestData<SeedPresetsResult>(
    '/templates/seed-presets', { method: 'POST' },
  );
}
