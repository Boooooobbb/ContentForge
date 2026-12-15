import { requestData } from '@/shared/api';
import type {
  ManualMaterialPayload,
  Material,
  SourcePayload,
} from '@/shared/types';
import type {
  EnhancedFetchResult,
  EnhancedManualMaterialResult,
  EnrichedSource,
  EnrichMaterialResult,
  ListMaterialsParams,
  ListSourcesParams,
  MaterialToTopicResult,
  MaterialUpdatePayload,
  OpmlExportResult,
  OpmlImportPayload,
  OpmlImportResult,
  ParseUrlResult,
  SchedulerStatus,
  SourceHealthSummary,
  TestFeedResult,
} from './types';

export type ManualMaterialResponse = EnhancedManualMaterialResult;

export interface ApiResult<T> {
  data: T;
}

export async function listSources(
  params?: ListSourcesParams,
): Promise<ApiResult<EnrichedSource[]>> {
  const search = new URLSearchParams();
  if (params?.sourceType && params.sourceType !== 'all') {
    search.set('source_type', params.sourceType);
  }
  if (params?.isActive !== undefined && params.isActive !== 'all') {
    search.set('is_active', String(params.isActive));
  }
  if (params?.q && params.q.trim()) {
    search.set('q', params.q.trim());
  }
  if (params?.sortBy && params.sortBy !== 'id') {
    search.set('sort_by', params.sortBy);
  }
  const queryStr = search.toString();
  const path = queryStr ? `/sources?${queryStr}` : '/sources';

  return requestData<EnrichedSource[]>(path);
}

export async function createSource(payload: SourcePayload): Promise<ApiResult<EnrichedSource>> {
  return requestData<EnrichedSource>(
    '/sources', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateSource(
  sourceId: number,
  payload: SourcePayload,
): Promise<ApiResult<EnrichedSource>> {
  return requestData<EnrichedSource>(
    `/sources/${sourceId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function deleteSource(sourceId: number): Promise<ApiResult<{ deleted: boolean }>> {
  return requestData<{ deleted: boolean }>(
    `/sources/${sourceId}`, {
      method: 'DELETE',
    },
  );
}

export async function toggleSource(sourceId: number): Promise<ApiResult<EnrichedSource>> {
  return requestData<EnrichedSource>(
    `/sources/${sourceId}/toggle`, {
      method: 'PATCH',
    },
  );
}

export async function getHealthSummary(): Promise<ApiResult<SourceHealthSummary>> {
  return requestData<SourceHealthSummary>('/sources/health-summary');
}

export async function importOpmlSources(
  payload: OpmlImportPayload,
): Promise<ApiResult<OpmlImportResult>> {
  return requestData<OpmlImportResult>(
    '/sources/opml/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function exportOpmlSources(): Promise<ApiResult<OpmlExportResult>> {
  return requestData<OpmlExportResult>('/sources/opml/export');
}

export async function testRssFeed(url: string): Promise<ApiResult<TestFeedResult>> {
  return requestData<TestFeedResult>(
    '/sources/test-feed', {
      method: 'POST',
      body: JSON.stringify({ url }),
    },
  );
}

export async function fetchSourceNow(sourceId: number): Promise<ApiResult<EnhancedFetchResult>> {
  return requestData<EnhancedFetchResult>(
    `/sources/${sourceId}/fetch`, {
      method: 'POST',
    },
  );
}

export async function fetchAllSources(): Promise<ApiResult<EnhancedFetchResult>> {
  return requestData<EnhancedFetchResult>(
    '/sources/fetch-all', {
      method: 'POST',
    },
  );
}

export async function fetchDueSources(): Promise<ApiResult<EnhancedFetchResult>> {
  return requestData<EnhancedFetchResult>(
    '/sources/fetch-due', {
      method: 'POST',
    },
  );
}

export async function getSchedulerStatus(): Promise<ApiResult<SchedulerStatus>> {
  return requestData<SchedulerStatus>('/sources/scheduler/status');
}

export async function toggleScheduler(payload: {
  enabled: boolean;
  tick_seconds?: number;
}): Promise<ApiResult<SchedulerStatus>> {
  return requestData<SchedulerStatus>(
    '/sources/scheduler/toggle', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function listMaterials(
  params?: ListMaterialsParams,
): Promise<ApiResult<Material[]>> {
  const search = new URLSearchParams();
  if (params?.sourceId != null) {
    search.set('source_id', String(params.sourceId));
  }
  if (params?.q && params.q.trim()) {
    search.set('q', params.q.trim());
  }
  if (params?.tag && params.tag.trim()) {
    search.set('tag', params.tag.trim());
  }
  if (params?.hours != null && params.hours > 0) {
    search.set('hours', String(params.hours));
  }
  if (params?.onlyManual) {
    search.set('only_manual', 'true');
  }
  search.set('include_content', params?.includeContent === true ? 'true' : 'false');
  const queryStr = search.toString();
  const path = queryStr ? `/sources/materials?${queryStr}` : '/sources/materials';

  return requestData<Material[]>(path);
}

export async function parseWebpageUrl(url: string): Promise<ApiResult<ParseUrlResult>> {
  return requestData<ParseUrlResult>(
    '/sources/materials/parse-url', {
      method: 'POST',
      body: JSON.stringify({ url }),
    },
  );
}

export async function getMaterialDetail(
  materialId: number,
): Promise<ApiResult<Material>> {
  return requestData<Material>(
    `/sources/materials/${materialId}`);
}

export async function createManualMaterial(
  payload: ManualMaterialPayload,
): Promise<ApiResult<EnhancedManualMaterialResult>> {
  return requestData<EnhancedManualMaterialResult>(
    '/sources/materials/manual', {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateMaterial(
  materialId: number,
  payload: MaterialUpdatePayload,
): Promise<ApiResult<Material>> {
  return requestData<Material>(
    `/sources/materials/${materialId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function enrichMaterialContent(
  materialId: number,
): Promise<ApiResult<EnrichMaterialResult>> {
  return requestData<EnrichMaterialResult>(
    `/sources/materials/${materialId}/enrich-content`, {
      method: 'POST',
    },
  );
}

export async function deleteMaterial(
  materialId: number,
): Promise<ApiResult<{ deleted: boolean; id: number }>> {
  return requestData<{ deleted: boolean; id: number }>(
    `/sources/materials/${materialId}`, {
      method: 'DELETE',
    },
  );
}

export async function convertMaterialToTopic(
  materialId: number,
): Promise<ApiResult<MaterialToTopicResult>> {
  return requestData<MaterialToTopicResult>(
    `/sources/materials/${materialId}/to-topic`, {
      method: 'POST',
    },
  );
}
