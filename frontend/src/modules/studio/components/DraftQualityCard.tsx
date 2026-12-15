import { useState } from 'react';
import type {
  DraftEditorialPlan,
  DraftQualityReport,
} from '@/shared/types';

export interface DraftQualityCardProps {
  qualityReport: DraftQualityReport | null | undefined;
  editorialPlan?: DraftEditorialPlan | null;
  actionsDisabled: boolean;
  isRegenerating: boolean;
  onQuickPolish: (instruction: string) => void;
}

const QUICK_POLISH_ACTIONS: Array<{ label: string; instruction: string }> = [
  {
    label: '去 AI 味',
    instruction:
      '删去「值得注意的是/总而言之/赋能」等 AI 常见套话，改成一线从业者聊干货的自然口语，用具体动作和数字替代抽象评价。',
  },
  {
    label: '切短长段落',
    instruction:
      '保持核心事实不变，把超过 140 字的长段落拆分为 60–110 字的手机端短段落，增强呼吸感。',
  },
  {
    label: '强化事实溯源',
    instruction:
      '核对正文每一处核心论断，尽量把已勾选素材里的真实数据、时间点和对比细节写实，删除依据不足的论断。',
  },
  {
    label: '锐化开头张力',
    instruction:
      '保留后端大纲核心结构，重写前两段开头钩子，直接抛出反差现象或核心判断，删去铺垫废话。',
  },
];

function getGradeBadgeClasses(grade: string): string {
  if (grade === 'A+' || grade === 'A') {
    return 'border-[#c4dddd] bg-[#edf5f5] text-[#016a71]';
  }
  if (grade === 'B') {
    return 'border-[#e2d4b7] bg-[#f7f2e7] text-[#8a5a18]';
  }
  return 'border-[#dec7ba] bg-[#f7f0eb] text-[#9a3412]';
}

function getBarFillClasses(score: number): string {
  if (score >= 84) return 'bg-[#016a71]';
  if (score >= 72) return 'bg-[#8a5a18]';
  return 'bg-[#9a3412]';
}

export function DraftQualityCard({
  qualityReport,
  editorialPlan,
  actionsDisabled,
  isRegenerating,
  onQuickPolish,
}: DraftQualityCardProps) {
  const [detailsOpen, setDetailsOpen] = useState<boolean>(false);
  const [selectedDimKey, setSelectedDimKey] = useState<string | null>(null);
  const [planOpen, setPlanOpen] = useState<boolean>(false);

  if (!qualityReport) {
    return null;
  }

  const coveragePercent = Math.round(
    Math.max(0, Math.min(1, qualityReport.citation_coverage)) * 100,
  );
  const selectedDimension =
    qualityReport.dimensions.find((dim) => dim.key === selectedDimKey) ?? null;
  const hasEditorialPlan = Boolean(
    editorialPlan &&
      (editorialPlan.core_thesis?.trim() ||
        editorialPlan.reader_takeaway?.trim()),
  );
  const polishDisabled = actionsDisabled || isRegenerating;

  return (
    <section
      aria-label="成稿质检"
      className="space-y-3 rounded-[12px] border border-[#e5e3de] bg-[#fdfbfa] p-3.5"
    >
      {/* Header & Compact Summary */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h3 className="text-[13px] font-medium text-[#27251e]">成稿质检</h3>
            <span
              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums ${getGradeBadgeClasses(qualityReport.grade)}`}
            >
              {qualityReport.overall_score} 分 · {qualityReport.grade}
            </span>
          </div>
          <button
            type="button"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((prev) => !prev)}
            className="text-[11px] font-normal text-[#72706b] transition-colors hover:text-[#27251e]"
          >
            {detailsOpen ? '收起' : '详情与精修'}
          </button>
        </div>

        <p className="text-[11px] font-normal tabular-nums text-[#92918b]">
          {qualityReport.paragraph_count} 段 · 均{' '}
          {qualityReport.avg_paragraph_chars} 字 · 引用 {coveragePercent}%
          {qualityReport.invalid_refs.length > 0 && (
            <span className="ml-1.5 text-[#9a3412]">
              · 越界引用 {qualityReport.invalid_refs.length} 处
            </span>
          )}
        </p>

        {qualityReport.summary && (
          <p className="text-[12px] font-normal leading-[1.5] text-[#72706b]">
            {qualityReport.summary}
          </p>
        )}

        {qualityReport.cliche_hits.length > 0 && (
          <div className="rounded-[8px] border border-[#e2d4b7] bg-[#f7f2e7]/80 px-2.5 py-1.5 text-[11px] font-normal leading-[1.5] text-[#8a5a18]">
            疑似 AI 腔：{qualityReport.cliche_hits.join('、')}
          </div>
        )}
      </div>

      {detailsOpen && (
        <>
          {/* 6-Dimension Compact Grid */}
          {qualityReport.dimensions.length > 0 && (
            <div className="space-y-2 border-t border-[#e5e3de] pt-2.5">
              <div className="grid grid-cols-2 gap-x-3 gap-y-2">
                {qualityReport.dimensions.map((dim) => {
                  const clamped = Math.max(0, Math.min(100, Math.round(dim.score)));
                  const isSelected = selectedDimKey === dim.key;
                  return (
                    <button
                      key={dim.key}
                      type="button"
                      title={dim.note}
                      aria-pressed={isSelected}
                      onClick={() =>
                        setSelectedDimKey((prev) =>
                          prev === dim.key ? null : dim.key,
                        )
                      }
                      className={`group space-y-1 rounded-[8px] px-1.5 py-1 text-left transition-colors ${
                        isSelected
                          ? 'bg-[#f4f1ea]'
                          : 'hover:bg-[#f4f1ea]/70'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1 text-[11px] leading-[1.4]">
                        <span className="truncate font-normal text-[#72706b] group-hover:text-[#27251e]">
                          {dim.label}
                        </span>
                        <span className="shrink-0 font-medium tabular-nums text-[#27251e]">
                          {clamped}
                        </span>
                      </div>
                      <div className="h-1 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${getBarFillClasses(clamped)}`}
                          style={{ width: `${clamped}%` }}
                        />
                      </div>
                    </button>
                  );
                })}
              </div>

              {selectedDimension?.note && (
                <p className="rounded-[8px] border border-[#e5e3de] bg-[#f4f1ea]/80 px-2.5 py-1.5 text-[11px] font-normal leading-[1.5] text-[#72706b]">
                  <span className="font-medium text-[#27251e]">
                    {selectedDimension.label}：
                  </span>
                  {selectedDimension.note}
                </p>
              )}
            </div>
          )}

          {/* Actionable Suggestions (up to 3) */}
          {qualityReport.suggestions.length > 0 && (
            <div className="space-y-1 border-t border-[#e5e3de] pt-2.5">
              <div className="text-[11px] font-normal text-[#92918b]">精修建议</div>
              <ul className="list-disc space-y-1 pl-4 text-[11px] font-normal leading-[1.5] text-[#72706b]">
                {qualityReport.suggestions.slice(0, 3).map((tip, idx) => (
                  <li key={idx}>{tip}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Collapsible Editorial Plan */}
          {hasEditorialPlan && editorialPlan && (
            <div className="border-t border-[#e5e3de] pt-2.5">
              <button
                type="button"
                aria-expanded={planOpen}
                onClick={() => setPlanOpen((prev) => !prev)}
                className="flex w-full items-center justify-between gap-2 rounded-[8px] px-1 py-0.5 text-left text-[12px] font-medium text-[#27251e] transition-colors hover:bg-[#f2efe9]"
              >
                <span>AI 写作策略</span>
                <span className="text-[11px] font-normal text-[#72706b]">
                  {planOpen ? '收起' : '展开'}
                </span>
              </button>

              {planOpen && (
                <div className="mt-2 space-y-2 rounded-[10px] border border-[#e5e3de] bg-[#faf8f5] p-2.5 text-[11px] font-normal leading-[1.55] text-[#72706b]">
                  {editorialPlan.core_thesis?.trim() && (
                    <div>
                      <span className="font-medium text-[#27251e]">核心论点：</span>
                      {editorialPlan.core_thesis}
                    </div>
                  )}
                  {editorialPlan.reader_takeaway?.trim() && (
                    <div>
                      <span className="font-medium text-[#27251e]">读者带走：</span>
                      {editorialPlan.reader_takeaway}
                    </div>
                  )}
                  {editorialPlan.evidence_allocation?.length > 0 && (
                    <div className="space-y-1 border-t border-[#e5e3de] pt-1.5">
                      <div className="text-[11px] text-[#92918b]">证据分布</div>
                      <ul className="space-y-1">
                        {editorialPlan.evidence_allocation.slice(0, 4).map((item, idx) => (
                          <li key={idx} className="leading-[1.45]">
                            <span className="font-medium text-[#27251e]">
                              {item.section}
                            </span>
                            {item.refs.length > 0 && (
                              <span className="ml-1 font-mono text-[10px] text-[#016a71]">
                                {item.refs.map((r) => `[${r}]`).join('')}
                              </span>
                            )}
                            {item.key_fact ? `：${item.key_fact}` : ''}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* 4 One-Click Quick Polish Buttons */}
          <div className="space-y-2 border-t border-[#e5e3de] pt-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-normal text-[#92918b]">
                一键精修
              </span>
              {isRegenerating && (
                <span className="text-[11px] font-normal text-[#016a71]">
                  正在精修…
                </span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              {QUICK_POLISH_ACTIONS.map((action) => (
                <button
                  key={action.label}
                  type="button"
                  disabled={polishDisabled}
                  title={action.instruction}
                  onClick={() => onQuickPolish(action.instruction)}
                  className="rounded-[8px] border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-1.5 text-center text-[12px] font-normal text-[#27251e] transition-colors hover:border-[#016a71]/60 hover:bg-[#edf5f5]/70 hover:text-[#016a71] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {action.label}
                </button>
              ))}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
