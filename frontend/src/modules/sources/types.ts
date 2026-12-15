import type {
  FetchResult,
  ManualMaterialResult,
  Material,
  Source,
  SourceType,
} from '@/shared/types';

export type SourceSortBy = 'id' | 'weight' | 'last_fetched_at';

export type SingleFetchStatus = 'live' | 'not_modified' | 'failed';

export type FetchMode = SingleFetchStatus | 'mixed';

export type DedupReason = 'url' | 'title_similarity';

export interface SourceHealth {
  last_status: SingleFetchStatus;
  last_error: string | null;
  consecutive_failures: number;
  last_duration_ms: number | null;
  last_fetched_count: number;
  last_inserted_count: number;
  last_checked_at: string | null;
}

export interface EnrichedSource extends Source {
  material_count?: number;
  next_fetch_at?: string | null;
  is_due?: boolean;
  health?: SourceHealth | null;
}

export interface DedupDetailItem {
  title: string;
  url: string;
  reason: DedupReason;
  similarity: number | null;
  matched_title: string;
}

export interface PerSourceFetchResult {
  source_id: number;
  source_name: string;
  fetched_count: number;
  inserted_count: number;
  deduplicated_count: number;
  url_dedup_count?: number;
  title_dedup_count?: number;
  fetch_mode: FetchMode;
  error_message?: string | null;
  duration_ms?: number;
}

export interface EnhancedFetchResult extends FetchResult {
  url_dedup_count?: number;
  title_dedup_count?: number;
  fetch_mode?: FetchMode;
  dedup_details?: DedupDetailItem[];
  due_count?: number;
  sources_processed?: number;
  failed_sources_count?: number;
  duration_ms?: number;
  not_modified?: boolean;
  error_message?: string | null;
  results?: PerSourceFetchResult[];
}

export interface FetchRunHistoryItem {
  timestamp: string;
  scope: string;
  source_id: number | null;
  source_name: string;
  fetch_mode: FetchMode;
  fetched_count: number;
  inserted_count: number;
  deduplicated_count: number;
  duration_ms: number | null;
  error_message: string | null;
}

export interface SourceHealthSummary {
  total_rss: number;
  total_materials?: number;
  healthy_count: number;
  failing_count: number;
  untested_count: number;
  recent_runs: FetchRunHistoryItem[];
}

export interface OpmlImportPayload {
  opml_xml: string;
  default_ip_topic?: string;
  default_weight?: number;
  default_interval_minutes?: number;
}

export interface OpmlImportResult {
  total_found: number;
  imported_count: number;
  skipped_count: number;
  sources: EnrichedSource[];
  skipped_urls: string[];
}

export interface OpmlExportResult {
  filename: string;
  opml_xml: string;
  source_count: number;
}

export interface MaterialUpdatePayload {
  title?: string;
  url?: string;
  summary?: string;
  content?: string;
  source_name?: string;
  tags?: string[];
}

export interface EnrichMaterialResult {
  material: Material;
  enriched: boolean;
  added_chars: number;
  error: string | null;
}

export interface FeedSampleItem {
  title: string;
  url: string;
  summary: string;
  published_at: string | null;
}

export interface TestFeedResult {
  reachable: boolean;
  feed_title: string;
  feed_format: 'rss' | 'atom' | 'aihot' | 'unknown';
  item_count: number;
  sample_items: FeedSampleItem[];
  error: string | null;
}

export interface SchedulerStatus {
  enabled: boolean;
  tick_seconds: number;
  due_sources_count: number;
  last_run_at: string | null;
  last_run_summary: string | Record<string, unknown> | null;
}

export interface ParseUrlResult {
  success: boolean;
  url: string;
  title: string;
  summary: string;
  content: string;
  source_name: string;
  suggested_tags: string[];
  error: string | null;
}

export interface EnhancedManualMaterialResult extends ManualMaterialResult {
  deduplicated?: boolean;
  dedup_reason?: DedupReason | null;
  dedup_similarity?: number | null;
  matched_title?: string | null;
}

export interface MaterialToTopicResult {
  topic_id: number;
  material_id: number;
  title: string;
}

export interface ListSourcesParams {
  sourceType?: SourceType | 'all';
  isActive?: boolean | 'all';
  q?: string;
  sortBy?: SourceSortBy;
}

export interface ListMaterialsParams {
  sourceId?: number | null;
  q?: string;
  tag?: string;
  hours?: number | null;
  onlyManual?: boolean;
  includeContent?: boolean;
}

export interface RecommendedFeedPreset {
  name: string;
  url: string;
  tags: string[];
  ip_topic: string;
  weight: number;
  fetch_interval_minutes: number;
  description: string;
}
