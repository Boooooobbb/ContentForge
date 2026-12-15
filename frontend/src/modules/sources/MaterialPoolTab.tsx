import { StoryButton } from '@/shared/StoryDialog';
import { useMemo, useState } from 'react';
import { Search } from 'lucide-react';
import { ActionMenu, Button, Card, EmptyState } from '@/shared/components/ui';
import type { Material } from '@/shared/types';
import type { EnrichedSource } from './types';
import {
  extractDomain,
  formatDateTime,
  TIME_WINDOW_OPTIONS,
} from './utils';

interface MaterialPoolTabProps {
  materials: Material[];
  allSources: EnrichedSource[];
  availableTags: string[];
  loading: boolean;
  loadingMaterialId?: number | null;
  searchQuery: string;
  sourceFilterId: string;
  selectedTag: string;
  selectedHours: number | null;
  deletingMaterialId: number | null;
  convertingMaterialId: number | null;
  enrichingMaterialId: number | null;
  onSearchQueryChange: (q: string) => void;
  onSourceFilterChange: (sourceId: string) => void;
  onTagChange: (tag: string) => void;
  onHoursChange: (hours: number | null) => void;
  syncingHot: boolean;
  onSyncHot: (source: EnrichedSource) => void;
  onResetFilters: () => void;
  onOpenManualModal: () => void;
  onExpandMaterial?: (material: Material) => void;
  onEditMaterial: (material: Material) => void;
  onEnrichMaterial: (material: Material) => void;
  onDeleteMaterial: (material: Material) => void;
  onConvertToTopic: (material: Material) => void;
}

export function MaterialPoolTab({
  materials,
  allSources,
  availableTags,
  loading,
  loadingMaterialId = null,
  searchQuery,
  sourceFilterId,
  selectedTag,
  selectedHours,
  deletingMaterialId,
  convertingMaterialId,
  enrichingMaterialId,
  onSearchQueryChange,
  onSourceFilterChange,
  onTagChange,
  onHoursChange,
  syncingHot,
  onSyncHot,
  onResetFilters,
  onOpenManualModal,
  onExpandMaterial,
  onEditMaterial,
  onEnrichMaterial,
  onDeleteMaterial,
  onConvertToTopic,
}: MaterialPoolTabProps) {
  const [expandedMaterialId, setExpandedMaterialId] = useState<number | null>(null);

  const hotSource = allSources.find((source) => source.url === 'https://aihot.news/api/v1/agent/hot');
  const showingHot = hotSource && sourceFilterId === String(hotSource.id);
  const hasActiveFilters = Boolean(
    searchQuery.trim() ||
      sourceFilterId !== 'all' ||
      selectedTag.trim() ||
      selectedHours !== null,
  );

  const displayTags = useMemo(() => {
    const merged = new Set<string>(availableTags);
    if (selectedTag.trim()) {
      merged.add(selectedTag.trim());
    }
    return Array.from(merged).slice(0, 14);
  }, [availableTags, selectedTag]);

  return (
    <div className="space-y-4">
      {hotSource && (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            aria-pressed={Boolean(showingHot)}
            className="rounded-full border border-[#016a71] px-3 py-1.5 text-[13px] font-medium text-[#016a71] aria-pressed:bg-[#016a71] aria-pressed:text-white"
            onClick={() => {
              onResetFilters();
              if (!showingHot) onSourceFilterChange(String(hotSource.id));
            }}
          >
            AIHOT 热点榜
          </button>
          {showingHot && (
            <Button size="xs" variant="outline" loading={syncingHot}
              disabled={!hotSource.is_active || syncingHot} onClick={() => onSyncHot(hotSource)}>
              同步榜单
            </Button>
          )}
          {showingHot && (
            <span className="text-[12px] text-[#72706b]">
              {hotSource.last_fetched_at
                ? "按榜单名次排列 · 上次同步 " + formatDateTime(hotSource.last_fetched_at)
                : "点击同步榜单，获取当前热点"}
            </span>
          )}
        </div>
      )}
      <p className="text-[13px] text-[#72706b]">
        每天北京时间 00:00 清空素材池。未引用的往日素材会永久删除，选题和稿件已引用的素材仍可在原文中查看。
      </p>
      <div className="flex flex-col gap-2.5 sm:flex-row sm:flex-wrap sm:items-center">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#92918b]" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
            placeholder="搜索素材标题、正文关键词或标签…"
            className="w-full rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] py-1.5 pl-8 pr-3 text-[13px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="按来源筛选素材"
            value={sourceFilterId}
            onChange={(e) => onSourceFilterChange(e.target.value)}
            className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
          >
            <option value="all">全部来源</option>
            <option value="manual">仅看手动录入</option>
            {allSources.map((src) => (
              <option key={src.id} value={String(src.id)}>
                {src.name}
                {typeof src.material_count === 'number' ? ` (${src.material_count})` : ''}
              </option>
            ))}
          </select>

          <select
            aria-label="按入库时间筛选"
            value={selectedHours === null ? '' : String(selectedHours)}
            onChange={(e) => {
              const raw = e.target.value;
              onHoursChange(raw ? Number(raw) : null);
            }}
            className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
          >
            {TIME_WINDOW_OPTIONS.map((opt) => (
              <option key={opt.label} value={opt.hours === null ? '' : String(opt.hours)}>
                {opt.label}
              </option>
            ))}
          </select>

          {displayTags.length > 0 ? (
            <select
              aria-label="按标签筛选"
              value={selectedTag}
              onChange={(e) => onTagChange(e.target.value)}
              className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
            >
              <option value="">全部标签</option>
              {displayTags.map((tag) => (
                <option key={tag} value={tag}>
                  #{tag}
                </option>
              ))}
            </select>
          ) : null}

          {hasActiveFilters ? (
            <button
              type="button"
              onClick={onResetFilters}
              className="px-1.5 py-1 text-[12px] text-[#72706b] transition-colors hover:text-[#27251e]"
            >
              清空
            </button>
          ) : null}
        </div>
      </div>

      {/* 素材卡片列表 */}
      {loading ? (
        <Card padding="lg">
          <div className="py-10 text-center text-[14px] text-[#72706b]">正在加载原始素材池…</div>
        </Card>
      ) : materials.length === 0 ? (
        <EmptyState
          title={hasActiveFilters ? "没有符合筛选条件的今日素材" : "今天还没有素材"}
          description="可立即抓取订阅源，或手动录入今天的素材。"
          action={
            <div className="flex flex-wrap items-center justify-center gap-2">
              {hasActiveFilters ? (
                <Button variant="outline" onClick={onResetFilters}>
                  重置筛选
                </Button>
              ) : null}
              <Button variant="primary" onClick={onOpenManualModal}>
                手动录入素材
              </Button>
            </div>
          }
        />
      ) : (
        <div className="space-y-3">
          {materials.map((item) => {
            const isExpanded = expandedMaterialId === item.id;
            const isConverting = convertingMaterialId === item.id;
            const isDeleting = deletingMaterialId === item.id;
            const isEnriching = enrichingMaterialId === item.id;
            const isFetchingDetail = loadingMaterialId === item.id;
            const contentChars = item.content_length ?? item.content.length;
            const rowBusy = isConverting || isDeleting || isEnriching;
            const canExpand = contentChars > (item.summary?.length ?? 0);

            const toggleMaterialExpand = () => {
              const nextExpanded = !isExpanded;
              setExpandedMaterialId(nextExpanded ? item.id : null);
              if (nextExpanded && !item.content && onExpandMaterial) {
                onExpandMaterial(item);
              }
            };

            return (
              <Card key={item.id} padding="sm">
                <div className="space-y-2">
                  <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-[#92918b]">
                        {item.aihot && (
                          <>
                            <span className="rounded-md bg-[#e2f0ee] px-2 py-0.5 font-semibold text-[#016a71]">
                              AIHOT 第 {item.aihot.rank} 名
                            </span>
                            <StoryButton material={item} disabled={rowBusy} />
                            <span>榜单 · {item.aihot.source_count} 个信源 · 最新进展 {item.aihot.latest}（北京时间）</span>
                          </>
                        )}
                        <span className="font-medium text-[#72706b]">
                          {item.source_name || (item.is_manual ? '手动录入' : 'RSS 订阅')}
                        </span>
                        <span>·</span>
                        <span className="tabular-nums">{contentChars} 字</span>
                        {item.url ? (
                          <>
                            <span>·</span>
                            <span>{extractDomain(item.url)}</span>
                          </>
                        ) : null}
                      </div>
                      <h3 className="text-[16px] font-medium leading-[1.4] text-[#27251e]">
                        {item.title}
                      </h3>
                    </div>

                    <div className="flex shrink-0 items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="primary"
                        loading={isConverting}
                        disabled={rowBusy && !isConverting}
                        onClick={() => onConvertToTopic(item)}
                      >
                        去写稿
                      </Button>

                      <ActionMenu
                        size="sm"
                        ariaLabel={`素材 ${item.title} 更多操作`}
                        items={[
                          {
                            label: isExpanded ? '收起正文' : '展开正文',
                            hidden: !canExpand,
                            onClick: toggleMaterialExpand,
                          },
                          {
                            label: '打开原文链接',
                            hidden: !item.url,
                            onClick: () => {
                              if (item.url) {
                                window.open(item.url, '_blank', 'noopener,noreferrer');
                              }
                            },
                          },
                          {
                            label: isEnriching ? '正在抓取全文…' : '抓取原文全文',
                            hidden: !item.url,
                            disabled: rowBusy,
                            onClick: () => onEnrichMaterial(item),
                          },
                          {
                            label: '编辑补料',
                            disabled: rowBusy,
                            onClick: () => onEditMaterial(item),
                          },
                          {
                            label: isDeleting ? '正在删除…' : '删除素材',
                            danger: true,
                            disabled: rowBusy,
                            onClick: () => onDeleteMaterial(item),
                          },
                        ]}
                      />
                    </div>
                  </div>

                  <p className="text-[14px] leading-[1.55] text-[#72706b]">
                    {item.summary || item.content.slice(0, 160)}
                  </p>

                  {isExpanded ? (
                    <div className="whitespace-pre-wrap rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-3.5 text-[13px] leading-[1.6] text-[#27251e]">
                      {item.content || (isFetchingDetail ? '正在加载原文正文…' : item.summary)}
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#e5e3de] pt-2 text-[12px] text-[#92918b]">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span>{formatDateTime(item.published_at || item.fetched_at, '时间未知')}</span>
                      {item.tags.slice(0, 3).map((tag) => {
                        const active = selectedTag === tag;
                        return (
                          <button
                            key={tag}
                            type="button"
                            onClick={() => onTagChange(active ? '' : tag)}
                            className={`transition-colors ${
                              active
                                ? 'font-medium text-[#016a71]'
                                : 'text-[#92918b] hover:text-[#27251e]'
                            }`}
                          >
                            #{tag}
                          </button>
                        );
                      })}
                    </div>

                    {canExpand ? (
                      <button
                        type="button"
                        onClick={toggleMaterialExpand}
                        className="text-[12px] font-normal text-[#72706b] transition-colors hover:text-[#27251e]"
                      >
                        {isExpanded ? '收起正文' : '展开正文'}
                      </button>
                    ) : null}
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
