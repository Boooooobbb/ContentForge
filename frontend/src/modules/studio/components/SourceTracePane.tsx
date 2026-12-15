import { useEffect, useRef, useState } from 'react';
import { Check } from 'lucide-react';
import type { CitationItem, Material } from '@/shared/types';

interface SourceTracePaneProps {
  availableMaterials: Material[];
  linkedMaterialIds: number[];
  selectedMaterialIds: number[];
  citations: CitationItem[];
  activeRefIndex: number | null;
  highlightToken: number;
  embedded?: boolean;
  loadingMaterialId?: number | null;
  onExpandMaterial?: (material: Material) => void;
  onToggleMaterial: (materialId: number) => void;
  onSelectMaterials: (ids: number[]) => void;
  onSelectLinkedOnly: () => void;
  onClearActiveRef: () => void;
}

function formatShortTime(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  const hour = String(date.getHours()).padStart(2, '0');
  const min = String(date.getMinutes()).padStart(2, '0');
  return `${month}-${day} ${hour}:${min}`;
}

export function SourceTracePane({
  availableMaterials,
  linkedMaterialIds,
  selectedMaterialIds,
  citations,
  activeRefIndex,
  highlightToken,
  embedded = false,
  loadingMaterialId = null,
  onExpandMaterial,
  onToggleMaterial,
  onSelectMaterials,
  onSelectLinkedOnly,
  onClearActiveRef,
}: SourceTracePaneProps) {
  const [filterMode, setFilterMode] = useState<'all' | 'cited'>('all');
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({});
  const cardRefs = useRef<Record<string, HTMLDivElement | null>>({});

  // Build lookup: materialId -> citation items referencing it
  const citationByMaterialId = new Map<number, CitationItem[]>();
  const orphanCitations: CitationItem[] = [];
  const availableIdSet = new Set(availableMaterials.map((m) => m.id));

  for (const citation of citations) {
    if (citation.material_id != null && availableIdSet.has(citation.material_id)) {
      const existing = citationByMaterialId.get(citation.material_id) ?? [];
      existing.push(citation);
      citationByMaterialId.set(citation.material_id, existing);
    } else {
      orphanCitations.push(citation);
    }
  }

  // Find which material matches the currently clicked citation [n]
  const activeCitation =
    activeRefIndex != null
      ? citations.find((c) => c.ref_index === activeRefIndex) ?? null
      : null;

  useEffect(() => {
    if (activeRefIndex == null || !activeCitation) return;

    const targetId = activeCitation.material_id;
    if (targetId != null && availableMaterials.some((m) => m.id === targetId)) {
      setExpandedIds((prev) => ({ ...prev, [targetId]: true }));
      const el = cardRefs.current[`mat-${targetId}`];
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
      return;
    }

    const orphanEl = cardRefs.current[`orphan-${activeCitation.ref_index}`];
    if (orphanEl) {
      orphanEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [activeRefIndex, highlightToken, activeCitation, availableMaterials]);

  const linkedSet = new Set(linkedMaterialIds);
  const selectedSet = new Set(selectedMaterialIds);

  const visibleMaterials =
    filterMode === 'cited'
      ? availableMaterials.filter((m) => citationByMaterialId.has(m.id))
      : availableMaterials;
  const allSelected = visibleMaterials.every(m => selectedSet.has(m.id));
  const toggleAll = () => {
    const next = new Set(selectedMaterialIds);
    for (const material of visibleMaterials) {
      if (allSelected) next.delete(material.id);
      else next.add(material.id);
    }
    onSelectMaterials([...next]);
  };

  const toggleExpand = (id: number) => {
    const nextExpanded = !expandedIds[id];
    setExpandedIds((prev) => ({ ...prev, [id]: nextExpanded }));
    if (nextExpanded && onExpandMaterial) {
      const mat = availableMaterials.find((item) => item.id === id);
      if (mat && !mat.content && (mat.content_length ?? 0) > 0) {
        onExpandMaterial(mat);
      }
    }
  };

  return (
    <div
      className={
        embedded
          ? 'flex h-full min-h-0 flex-col bg-transparent'
          : 'flex h-full flex-col overflow-hidden rounded-[16px] border border-[#d1d1cd] bg-[#fdfbfa] shadow-subtle'
      }
    >
      {/* Header */}
      <div
        className={
          embedded
            ? 'shrink-0 border-b border-[#e5e3de] px-3.5 py-2'
            : 'shrink-0 border-b border-[#e5e3de] px-4 py-3.5'
        }
      >
        {!embedded && (
          <div className="mb-2.5 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-[15px] font-medium leading-[1.35] text-[#27251e]">
                参考素材溯源
              </h2>
              <p className="text-[12px] font-normal leading-[1.43] text-[#92918b]">
                勾选参与生成的事实素材 · 点击 [1] 定位核验
              </p>
            </div>
            <span className="shrink-0 text-[11px] font-medium text-[#72706b] tabular-nums">
              已选 {selectedMaterialIds.length} / {availableMaterials.length}
            </span>
          </div>
        )}

        {/* Sub-toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3 text-[12px]">
            <button
              type="button"
              onClick={() => setFilterMode('all')}
              className={
                filterMode === 'all'
                  ? 'font-medium text-[#27251e]'
                  : 'text-[#72706b] hover:text-[#27251e]'
              }
            >
              全部 ({availableMaterials.length})
            </button>
            <button
              type="button"
              onClick={() => setFilterMode('cited')}
              className={
                filterMode === 'cited'
                  ? 'font-medium text-[#27251e]'
                  : 'text-[#72706b] hover:text-[#27251e]'
              }
            >
              已引用 ({citations.length})
            </button>
          </div>

          <div className="flex items-center gap-2.5 text-[11px]">
            {embedded && (
              <span className="tabular-nums text-[#92918b]">
                {selectedMaterialIds.length}/{availableMaterials.length}
              </span>
            )}
            {activeRefIndex != null && (
              <button
                type="button"
                onClick={onClearActiveRef}
                className="rounded-full bg-[#016a71] px-2 py-0.5 text-[11px] font-medium text-[#faf8f5] transition-opacity hover:opacity-90"
              >
                核验 [{activeRefIndex}] ×
              </button>
            )}
            {visibleMaterials.length > 0 && (
              <button type="button" className="text-xs text-teal-800 hover:underline" onClick={toggleAll}>
                {allSelected ? '取消全选' : '全选'}
              </button>
            )}
            {linkedMaterialIds.length > 0 && (
              <button
                type="button"
                onClick={onSelectLinkedOnly}
                className="text-[12px] font-normal text-[#72706b] underline-offset-4 transition-colors hover:text-[#27251e] hover:underline"
              >
                仅选关联
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Material rows list with hairline Warm Mist dividers */}
      <div
        className={
          embedded
            ? 'min-h-0 flex-1 overflow-y-auto'
            : 'max-h-[calc(100vh-260px)] flex-1 overflow-y-auto'
        }
      >
        {visibleMaterials.length === 0 && orphanCitations.length === 0 ? (
          <div className="px-5 py-12 text-center">
            <p className="text-[14px] font-medium text-[#27251e]">
              {filterMode === 'cited'
                ? '当前初稿尚未标注引用素材编号'
                : '暂无可用参考素材'}
            </p>
            <p className="mt-1.5 text-[12px] leading-[1.5] text-[#92918b]">
              {filterMode === 'cited'
                ? '点击「一键生成初稿」后，正文引用的事实素材会自动绑定 [1]、[2] 溯源编号'
                : '请先在「订阅与素材」中抓取或手动录入原始素材'}
            </p>
          </div>
        ) : (
          <div className="divide-y divide-[#d1d1cd]/70">
            {visibleMaterials.map((material) => {
              const isSelected = selectedSet.has(material.id);
              const isLinked = linkedSet.has(material.id);
              const matCitations = citationByMaterialId.get(material.id) ?? [];
              const isHighlighted =
                activeRefIndex != null &&
                matCitations.some((c) => c.ref_index === activeRefIndex);
              const isExpanded = Boolean(expandedIds[material.id]) || isHighlighted;

              return (
                <div
                  key={material.id}
                  ref={(node) => {
                    cardRefs.current[`mat-${material.id}`] = node;
                  }}
                  className={`border-l-2 px-4 py-4 transition-colors ${
                    isHighlighted
                      ? 'border-l-[#016a71] bg-[#f2ede4]'
                      : isSelected
                        ? 'border-l-transparent bg-transparent hover:bg-[#f4f1ea]/50'
                        : 'border-l-transparent bg-[#faf8f5]/60 opacity-75 hover:opacity-100'
                  }`}
                >
                  <div className="flex items-start gap-2.5">
                    <button
                      type="button"
                      onClick={() => onToggleMaterial(material.id)}
                      aria-label={isSelected ? '取消勾选该素材' : '勾选该素材作为参考'}
                      aria-pressed={isSelected}
                      className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[4px] border transition-colors ${
                        isSelected
                          ? 'border-[#27251e] bg-[#27251e] text-[#faf8f5]'
                          : 'border-[#d1d1cd] bg-[#fdfbfa] text-transparent hover:border-[#72706b]'
                      }`}
                    >
                      <Check className="h-3 w-3 stroke-[2.5]" />
                    </button>

                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[#72706b]">
                        {matCitations.map((c) => (
                          <span
                            key={c.ref_index}
                            className={`inline-flex items-center rounded-full px-2 py-0.5 font-mono text-[11px] font-medium ${
                              activeRefIndex === c.ref_index
                                ? 'bg-[#016a71] text-[#faf8f5]'
                                : 'bg-[#27251e] text-[#faf8f5]'
                            }`}
                          >
                            [{c.ref_index}]
                          </span>
                        ))}

                        <span>{material.source_name || '未知来源'}</span>
                        {isLinked && <span>· 关联</span>}
                        {material.is_manual && <span>· 手动</span>}

                        <span className="ml-auto font-normal text-[#92918b] tabular-nums">
                          {formatShortTime(material.published_at || material.fetched_at)}
                        </span>
                      </div>

                      <h3 className="mt-1.5 text-[14px] font-medium leading-[1.43] text-[#27251e]">
                        {material.title}
                      </h3>

                      {matCitations.length > 0 && matCitations[0].snippet && (
                        <div className="mt-2 rounded-[10px] border border-[#e5e3de] bg-[#f4f1ea] px-3 py-2 text-[12px] leading-[1.5] text-[#27251e]">
                          <span className="font-medium text-[#72706b]">
                            正文引用锚点：
                          </span>
                          {matCitations[0].snippet}
                        </div>
                      )}

                      <p className="mt-2 text-[13px] font-normal leading-[1.55] text-[#72706b]">
                        {isExpanded
                          ? material.content ||
                            (loadingMaterialId === material.id
                              ? '正在加载完整正文…'
                              : material.summary)
                          : material.summary || material.content.slice(0, 130)}
                      </p>

                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 pt-1 text-[12px]">
                        <div>
                          {material.url ? (
                            <a
                              href={material.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="text-[#72706b] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#016a71] hover:decoration-[#016a71]"
                            >
                              查看原文
                            </a>
                          ) : (
                            <span className="text-[#92918b]">纯文本</span>
                          )}
                        </div>

                        {(material.content_length ?? material.content.length) > 100 && (
                          <button
                            type="button"
                            onClick={() => toggleExpand(material.id)}
                            className="text-[#72706b] transition-colors hover:text-[#27251e]"
                          >
                            {isExpanded ? '收起' : '展开正文'}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}

            {orphanCitations.map((citation) => {
              const isHighlighted = activeRefIndex === citation.ref_index;
              return (
                <div
                  key={`orphan-${citation.ref_index}`}
                  ref={(node) => {
                    cardRefs.current[`orphan-${citation.ref_index}`] = node;
                  }}
                  className={`border-l-2 px-4 py-4 transition-colors ${
                    isHighlighted
                      ? 'border-l-[#016a71] bg-[#f2ede4]'
                      : 'border-l-transparent bg-transparent'
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`inline-flex items-center rounded-full px-2 py-0.5 font-mono text-[11px] font-medium ${
                        isHighlighted
                          ? 'bg-[#016a71] text-[#faf8f5]'
                          : 'bg-[#27251e] text-[#faf8f5]'
                      }`}
                    >
                      [{citation.ref_index}]
                    </span>
                    <span className="rounded-full border border-[#d1d1cd] bg-[#f2efe9] px-2 py-0.5 text-[11px] font-normal text-[#72706b]">
                      {citation.source_name}
                    </span>
                    <span className="rounded-full border border-[#e5e3de] bg-[#faf8f5] px-2 py-0.5 text-[11px] font-normal text-[#92918b]">
                      归档来源
                    </span>
                  </div>
                  <h3 className="mt-1.5 text-[14px] font-medium leading-[1.43] text-[#27251e]">
                    {citation.title}
                  </h3>
                  {citation.snippet && (
                    <p className="mt-1.5 text-[13px] font-normal leading-[1.55] text-[#72706b]">
                      {citation.snippet}
                    </p>
                  )}
                  {citation.url && (
                    <a
                      href={citation.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="mt-2 inline-block text-[12px] font-normal text-[#27251e] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#016a71] hover:decoration-[#016a71]"
                    >
                      查看原文
                    </a>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
