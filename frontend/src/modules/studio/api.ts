import { dedupeInFlight, getCached, invalidateCache, setCached } from '@/shared/cache';
import { API_BASE, checkSession, extractErrorMessage, requestData } from '@/shared/api';
import { DRAFT_VARIANT_SLOTS, readDraftEvents } from './draftStream';
import type {
  Article,
  ArticleAnnotation,
  ArticleStatus,
  Material,
  StudioContext,
  StudioGeneratedImage,
  TopicBriefing,
  WeChatExportResult,
  WritingLengthPreset,
  WritingStylePreset,
} from '@/shared/types';

export interface ReportOriginal {
  url: string;
  archived_url?: string;
  thumbnail?: string;
  report_key?: string;
  alt: string;
  source: string;
  title: string;
}

export async function archiveReportImage(articleId: number, image: ReportOriginal) {
  // A picker opened while writing may outlive the previous draft's archived copy.
  const { data } = await requestData<{url: string}>(`/studio/articles/${articleId}/assets`, {
    method: 'POST',
    body: JSON.stringify({ url: image.url, report_key: image.report_key }),
  });
  invalidateCache('studio:originals:' + articleId + ':');
  return data.url;
}

export async function fetchReportOriginals(article: Article): Promise<ReportOriginal[]> {
  const key = ['studio:originals', article.id, article.generation_count, article.selected_variant_id].join(':');
  const cached = getCached<ReportOriginal[]>(key);
  if (cached) return cached;
  return dedupeInFlight(key, async () => {
    const { data } = await requestData<ReportOriginal[]>('/studio/articles/' + article.id + '/report-images');
    return setCached(key, data);
  });
}

export interface GenerateImagePayload {
  article_id?: number | null;
  cover_icon_id?: string;
  prompt: string;
  style: string;
  aspect_ratio: string;
  usage: string;
  alt_text: string;
}

export interface GenerateDraftPayload {
  topic_id: number;
  material_ids: number[];
  report_image_ids?: string[];
  template_id: number;
  personal_viewpoint: string;
  length_preset?: WritingLengthPreset;
  style_preset?: WritingStylePreset;
}

export interface RegenerateArticlePayload {
  report_image_ids?: string[];
  template_id?: number;
  personal_viewpoint?: string;
  instruction?: string;
  material_ids?: number[];
  length_preset?: WritingLengthPreset;
  style_preset?: WritingStylePreset;
}

export interface SaveArticlePayload {
  expected_updated_at: string;
  content_markdown: string;
  title?: string;
  outline?: string[];
  status?: ArticleStatus;
  personal_viewpoint?: string;
}

export async function fetchStudioContext(params: {
  topicId?: number | null;
  articleId?: number | null;
  includeRecentContent?: boolean;
}): Promise<{ data: StudioContext }> {
  const search = new URLSearchParams();
  if (params.topicId != null) {
    search.set('topic_id', String(params.topicId));
  }
  if (params.articleId != null) {
    search.set('article_id', String(params.articleId));
  }
  search.set(
    'include_recent_content',
    params.includeRecentContent === true ? 'true' : 'false',
  );
  const qs = search.toString();
  const path = qs ? `/studio/context?${qs}` : '/studio/context';
  return requestData<StudioContext>(path);
}

export async function fetchTopicsForStudio(): Promise<{
  data: TopicBriefing[];
}> {
  return requestData<TopicBriefing[]>('/topics?lite=true');
}

export async function fetchStudioMaterialDetail(
  materialId: number,
): Promise<{ data: Material | null }> {
  return requestData<Material | null>(
    `/sources/materials/${materialId}`);
}

export async function startStudioDraft(
  payload: GenerateDraftPayload | RegenerateArticlePayload,
  articleId?: number,
) {
  const path = articleId ? `articles/${articleId}/regenerate` : 'generate';
  const response = await fetch(`${API_BASE}/studio/${path}?stream=true`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...payload, variant_count: DRAFT_VARIANT_SLOTS.length }),
  });
  checkSession(response);
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(extractErrorMessage(error, `请求失败（HTTP ${response.status}）`));
  }
  const events = readDraftEvents(response);
  const first = await events.next();
  if (first.done || !('article' in first.value)) throw new Error('未收到可用初稿');
  return { data: first.value.article, events };
}

type SavedArticle = Article & { released_images?: string[]; images?: StudioGeneratedImage[] };

export async function saveStudioArticle(
  articleId: number,
  payload: SaveArticlePayload,
  restore?: Blob,
): Promise<{ data: SavedArticle }> {
  if (restore) {
    const form = new FormData();
    form.append('image', restore, 'image');
    form.append('expected_updated_at', payload.expected_updated_at);
    form.append('content_markdown', payload.content_markdown);
    return requestData<SavedArticle>(`/studio/articles/${articleId}/restore-image`, {
      method: 'POST', body: form,
    });
  }
  return requestData<SavedArticle>(
    `/studio/articles/${articleId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function selectStudioArticleVariant(
  articleId: number,
  payload: {
    variant_id: string;
    expected_updated_at: string;
    current_title?: string;
    current_title_options?: string[];
    current_outline?: string[];
    current_content_markdown?: string;
  }
): Promise<{ data: SavedArticle }> {
  return requestData<SavedArticle>(
    `/studio/articles/${articleId}/select-variant`, { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function fetchStudioArticleAnnotations(
  articleId: number
): Promise<{ data: ArticleAnnotation[] }> {
  return requestData(
    `/studio/articles/${articleId}/annotations`);
}

export interface CreateAnnotationPayload {
  selected_text: string;
  start_offset: number;
  end_offset: number;
  comment: string;
  variant_id?: string | null;
}

export async function createStudioArticleAnnotation(
  articleId: number,
  payload: CreateAnnotationPayload,
): Promise<{ data: ArticleAnnotation }> {
  return requestData<ArticleAnnotation>(
    `/studio/articles/${articleId}/annotations`, { method: 'POST', body: JSON.stringify(payload) },
  );
}

function annotationPath(articleId: number, annotationId: string): string {
  return `/studio/articles/${articleId}/annotations/${encodeURIComponent(annotationId)}`;
}

export async function deleteStudioArticleAnnotation(
  articleId: number,
  annotationId: string
): Promise<{ data: { deleted: boolean; id: string; annotations: ArticleAnnotation[] } }> {
  try {
    return await requestData(
      annotationPath(articleId, annotationId), { method: 'DELETE' },
    );
  } catch (error) {
    const latest = await fetchStudioArticleAnnotations(articleId).catch(() => null);
    if (!latest || latest.data.some((item) => item.id === annotationId)) throw error;
    return { data: { deleted: true, id: annotationId, annotations: latest.data } };
  }
}

// Studio's API counts Unicode code points; DOM selections and JS slices count UTF-16 units.
export function toStudioOffset(text: string, index: number): number {
  return Array.from(text.slice(0, index)).length;
}

export function findNearestTextRange(text: string, excerpt: string, expectedIndex: number) {
  if (!excerpt) return null;
  if (text.slice(expectedIndex, expectedIndex + excerpt.length) === excerpt) {
    return { start: expectedIndex, end: expectedIndex + excerpt.length };
  }
  const before = expectedIndex > 0 ? text.lastIndexOf(excerpt, expectedIndex - 1) : -1;
  const after = text.indexOf(excerpt, expectedIndex);
  const index = before >= 0 && (after < 0 || expectedIndex - before <= after - expectedIndex)
    ? before
    : after;
  return index < 0 ? null : { start: index, end: index + excerpt.length };
}

export function resolveStudioAnnotationRange(markdown: string, annotation: ArticleAnnotation) {
  let expectedIndex = 0;
  let characterIndex = 0;
  for (const character of markdown) {
    if (characterIndex === annotation.start_offset) break;
    expectedIndex += character.length;
    characterIndex += 1;
  }
  const excerpt = annotation.status === 'applied' ? annotation.revised_text : annotation.selected_text;
  return findNearestTextRange(markdown, excerpt, expectedIndex);
}

export async function applyStudioArticleAnnotation(
  articleId: number,
  annotationId: string,
  payload: { content_markdown?: string; comment?: string }
): Promise<{ data: { article: Article; annotation: ArticleAnnotation; annotations: ArticleAnnotation[] } }> {
  return requestData(
    `${annotationPath(articleId, annotationId)}/apply`, { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function applyAllStudioArticleAnnotations(
  articleId: number,
  payload: { content_markdown?: string; variant_id?: string | null }
): Promise<{ data: { article: Article; annotations: ArticleAnnotation[]; applied_count: number; skipped_ids: string[] } }> {
  return requestData(
    `/studio/articles/${articleId}/annotations/apply-all`, { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function exportStudioArticleWechat(
  articleId: number
): Promise<{ data: WeChatExportResult }> {
  return requestData<WeChatExportResult>(
    `/studio/articles/${articleId}/export-wechat`, {
      method: 'POST',
    },
  );
}

export async function generateStudioImage(
  payload: GenerateImagePayload,
): Promise<{ data: StudioGeneratedImage }> {
  return requestData<StudioGeneratedImage>(
    '/studio/generate-image', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}
