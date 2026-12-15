export interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
}

export type SourceType = 'rss' | 'manual';

export type TopicStatus = 'pending' | 'selected' | 'starred' | 'ignored' | 'drafted';

export type TemplateCategory =
  | 'quick_comment'
  | 'deep_dive'
  | 'tool_review'
  | 'opinion_clash';

export type TemplateStatus = 'draft_pending' | 'active' | 'disabled';

export type ArticleStatus = 'draft' | 'in_review' | 'ready' | 'published';

export type SelfRating = 'good' | 'average' | 'poor';

export interface Source {
  id: number;
  name: string;
  source_type: SourceType;
  url: string;
  fetch_interval_minutes: number;
  tags: string[];
  ip_topic: string;
  weight: number;
  is_active: boolean;
  last_fetched_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SourcePayload {
  name: string;
  source_type: SourceType;
  url: string;
  fetch_interval_minutes: number;
  tags: string[];
  ip_topic: string;
  weight: number;
  is_active?: boolean;
}

export interface Material {
  aihot?: { rank: number; source_count: number; latest: string; synced_at: string };
  id: number;
  source_id: number | null;
  title: string;
  url: string;
  summary: string;
  content: string;
  content_length?: number;
  source_name: string;
  tags: string[];
  published_at: string | null;
  fetched_at: string;
  is_manual: boolean;
}

export interface ManualMaterialPayload {
  title: string;
  url: string;
  content: string;
  summary?: string;
  tags?: string[];
  source_name?: string;
  create_topic_directly: boolean;
}

export interface ManualMaterialResult {
  material: Material;
  created_topic_id: number | null;
}

export interface FetchResult {
  source_id?: number;
  fetched_count: number;
  inserted_count: number;
  deduplicated_count: number;
  materials?: Material[];
}

export interface TopicDimensionScores {
  heat: number;
  timeliness: number;
  relevance: number;
  depth: number;
  track_record: number;
}

export interface TopicDimensionBreakdownItem {
  key: 'heat' | 'timeliness' | 'relevance' | 'depth' | 'novelty' | 'track_record';
  label: string;
  score: number;
  weight: number;
  note: string;
}

export interface TopicScientificSignals {
  novelty: number;
  independent_sources: number;
  half_life_hours: number;
  evidence_density: number;
  feedback_adjustment: number;
  similar_covered_title: string | null;
  matched_keywords: string[];
  signal_tags: string[];
  preset: string;
  breakdown: TopicDimensionBreakdownItem[];
}

export interface TopicScreeningWeights {
  heat: number;
  timeliness: number;
  relevance: number;
  depth: number;
  novelty: number;
  track_record: number;
}

export interface TopicScreeningStrategy {
  preset: string;
  window_hours: number;
  max_daily_topics: number;
  per_source_cap: number;
  min_material_chars: number;
  novelty_lookback_days: number;
  focus_keywords: string[];
  mute_keywords: string[];
  weights: TopicScreeningWeights;
}

export interface TopicStrategyPreset {
  id: string;
  label: string;
  description: string;
  weights: TopicScreeningWeights;
}

export interface TopicFeedbackProfile {
  positive_terms: string[];
  negative_terms: string[];
  starred_count: number;
  ignored_count: number;
}

export interface TopicScreeningRunReport {
  ran_at: string;
  preset: string;
  scanned: number;
  in_window: number;
  filtered_low_quality: number;
  filtered_muted: number;
  filtered_duplicate: number;
  filtered_source_cap: number;
  kept_for_clustering: number;
  pregroups_count: number;
  llm_clusters: number;
  deduped_against_today: number;
  created_topics: number;
  used_fallback_window: boolean;
}

export interface TopicStrategyState {
  strategy: TopicScreeningStrategy;
  presets: TopicStrategyPreset[];
  feedback_profile: TopicFeedbackProfile;
  last_run: TopicScreeningRunReport | null;
}

export interface TopicBriefing {
  aihot_rank?: number;
  aihot_source_count?: number;
  aihot_latest?: string;
  id: number;
  title: string;
  one_line_summary: string;
  why_worth_writing: string;
  source_count: number;
  heat_score: number;
  timeliness_score: number;
  relevance_score: number;
  recommended_template_id: number | null;
  recommended_template_name: string | null;
  recommended_template_category?: TemplateCategory | null;
  composite_score?: number;
  recommendation_dimension?: string;
  recommendation_label?: string;
  recommendation_reason?: string;
  dimension_scores?: TopicDimensionScores;
  scientific_signals?: TopicScientificSignals;
  status: TopicStatus;
  is_manual: boolean;
  merged_from_ids: number[];
  briefing_date: string;
  materials: Material[];
  created_at: string;
  updated_at: string;
}

export interface ManualTopicPayload {
  title: string;
  url: string;
  content: string;
  one_line_summary?: string;
  why_worth_writing?: string;
  recommended_template_id?: number | null;
}

export interface OpeningHook {
  hook_type: string;
  writing_instruction: string;
  suggested_words: number;
}

export interface ArgumentSlot {
  slot_name: string;
  progression_logic: string;
  writing_guidance: string;
}

export interface Template {
  id: number;
  name: string;
  category: TemplateCategory;
  target_ip: string;
  status: TemplateStatus;
  title_formulas: string[];
  opening_hook: OpeningHook;
  argument_slots: ArgumentSlot[];
  case_citation_rules: string;
  ending_action: string;
  tone_style: string;
  forbidden_words: string[];
  case_preferences: string;
  extraction_rationale: string;
  source_article_id: number | null;
  created_at: string;
  updated_at: string;
}

export type TemplatePayload = Omit<Template, 'id' | 'created_at' | 'updated_at'>;

export interface TemplateExtractRequest {
  category: TemplateCategory;
  sample_articles: string[];
  highlight_note?: string;
  source_article_id?: number | null;
}

export interface TemplateExtractResult {
  suggested_name: string;
  category: TemplateCategory;
  title_formulas: string[];
  opening_hook: OpeningHook;
  argument_slots: ArgumentSlot[];
  case_citation_rules: string;
  ending_action: string;
  tone_style: string;
  forbidden_words: string[];
  case_preferences: string;
  extraction_rationale: string;
}

export interface TrialPreviewResult {
  preview_title: string;
  preview_outline: string[];
  preview_opening: string;
  alignment_note: string;
}

export interface ArticleStructureHeading {
  level: number;
  text: string;
}

export interface DeconstructedArticleInfo {
  url: string;
  title: string;
  author: string;
  publish_date: string | null;
  word_count: number;
  paragraph_count: number;
  heading_count: number;
  image_count: number;
  code_block_count: number;
  headings: ArticleStructureHeading[];
  opening: string;
  ending: string;
}

export interface StructureMapItem {
  original_section: string;
  abstract_role: string;
}

export interface PacingNotes {
  opening_strategy: string;
  paragraph_rhythm: string;
  heading_style: string;
  ending_strategy: string;
}

export interface TemplateDeconstructRequest {
  url?: string;
  manual_title?: string;
  manual_content?: string;
  category_override?: TemplateCategory | null;
  highlight_note?: string;
  source_article_id?: number | null;
}

export interface TemplateDeconstructResult extends TemplateExtractResult {
  needs_manual_paste: boolean;
  blocked: boolean;
  fetch_error: string | null;
  source_mode?: 'url_fetch' | 'manual_paste' | 'prefill_article';
  article_info: DeconstructedArticleInfo;
  genre_confidence?: number;
  category_reasons: string[];
  structure_map: StructureMapItem[];
  pacing_notes: PacingNotes;
  source_article_id?: number | null;
}

export interface SeedPresetsResult {
  inserted_count: number;
  skipped_count: number;
  inserted: Template[];
  templates: Template[];
}

export interface CitationItem {
  ref_index: number;
  material_id: number | null;
  title: string;
  url: string;
  source_name: string;
  snippet: string;
}

export type AnnotationStatus = 'open' | 'applied' | 'dismissed';

export type WritingLengthPreset = 'concise' | 'standard' | 'deep';
export type WritingStylePreset = 'balanced' | 'conversational' | 'sharp' | 'pragmatic';

export interface DraftQualityDimension {
  key: string;
  label: string;
  score: number;
  note: string;
}

export interface DraftQualityReport {
  overall_score: number;
  grade: 'A+' | 'A' | 'B' | 'C' | string;
  summary: string;
  char_count: number;
  paragraph_count: number;
  avg_paragraph_chars: number;
  max_paragraph_chars: number;
  citation_coverage: number;
  cited_refs: number[];
  invalid_refs: number[];
  cliche_hits: string[];
  forbidden_hits_scrubbed: number;
  dimensions: DraftQualityDimension[];
  suggestions: string[];
}

export interface DraftEditorialPlan {
  core_thesis: string;
  reader_takeaway: string;
  evidence_allocation: Array<{
    section: string;
    refs: number[];
    key_fact: string;
  }>;
}

export interface DraftVariant {
  id: string;
  label: string;
  angle_summary: string;
  title: string;
  title_options: string[];
  outline: string[];
  content_markdown: string;
  citations: CitationItem[];
  quality_report?: DraftQualityReport | null;
  editorial_plan?: DraftEditorialPlan | null;
}

export interface ArticleAnnotation {
  id: string;
  variant_id: string;
  selected_text: string;
  start_offset: number;
  end_offset: number;
  comment: string;
  status: AnnotationStatus;
  revised_text: string;
  revision_reason: string;
  created_at: string;
  updated_at: string;
}

export interface Article {
  id: number;
  topic_id: number | null;
  template_id: number | null;
  topic_title?: string | null;
  template_name?: string | null;
  template_category?: TemplateCategory | null;
  title: string;
  title_options: string[];
  outline: string[];
  content_markdown: string;
  citations: CitationItem[];
  personal_viewpoint: string;
  status: ArticleStatus;
  publish_url: string;
  self_rating: SelfRating | null;
  review_note: string;
  generation_count: number;
  draft_variants?: DraftVariant[];
  selected_variant_id?: string | null;
  annotations?: ArticleAnnotation[];
  quality_report?: DraftQualityReport | null;
  editorial_plan?: DraftEditorialPlan | null;
  created_at: string;
  updated_at: string;
}

export interface StudioContext {
  topic: TopicBriefing | null;
  available_materials: Material[];
  selected_material_ids: number[];
  active_templates: Template[];
  recommended_template_id: number | null;
  article: Article | null;
  image_config?: StudioImageConfig;
  images?: StudioGeneratedImage[];
}

export interface WeChatExportResult {
  html: string;
  plain_text: string;
  title: string;
}

export interface ArticleListResult {
  items: Article[];
  meta: {
    total: number;
    published_count: number;
    weekly_target: number;
  };
}

export interface WeeklyTargetSetting {
  weekly_target: number;
  published_count: number;
  min: number;
  max: number;
}

export interface StudioImageConfig {
  mode: 'placeholder' | 'openai_compatible';
  configured: boolean;
  model: string;
  supported_ratios: Array<{ value: string; label: string }>;
  supported_styles: Array<{ value: string; label: string }>;
}

export interface StudioGeneratedImage {
  id: string;
  article_id?: number | null;
  provider: string;
  is_placeholder: boolean;
  image_url: string;
  prompt: string;
  revised_prompt: string;
  style: string;
  aspect_ratio: string;
  usage: string;
  width: number;
  height: number;
  alt_text: string;
  markdown_snippet: string;
  notice?: string | null;
  created_at: string;
}

export interface WeeklyReviewGroup {
  template_id: number | null;
  template_name: string;
  template_category: TemplateCategory | null;
  template_status: TemplateStatus | null;
  articles: Article[];
  rating_summary: {
    good: number;
    average: number;
    poor: number;
  };
}

export const TEMPLATE_CATEGORY_LABELS: Record<TemplateCategory, string> = {
  quick_comment: '快讯速评',
  deep_dive: '深度拆解',
  tool_review: '工具实测',
  opinion_clash: '观点对垒',
};

export const TEMPLATE_STATUS_LABELS: Record<TemplateStatus, string> = {
  draft_pending: '草稿待验证',
  active: '启用',
  disabled: '停用',
};

export const TOPIC_STATUS_LABELS: Record<TopicStatus, string> = {
  pending: '待选',
  selected: '已选定',
  starred: '已标星',
  ignored: '已忽略',
  drafted: '已成稿',
};

export const ARTICLE_STATUS_LABELS: Record<ArticleStatus, string> = {
  draft: '草稿',
  in_review: '待审',
  ready: '可发',
  published: '已发',
};

export const SELF_RATING_LABELS: Record<SelfRating, string> = {
  good: '好',
  average: '一般',
  poor: '差',
};
