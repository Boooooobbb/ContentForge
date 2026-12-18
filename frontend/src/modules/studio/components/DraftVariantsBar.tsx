import { useEffect, useRef, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { Button } from '@/shared/components/ui';
import type { DraftVariant } from '@/shared/types';
import { DRAFT_VARIANT_SLOTS } from '../draftStream';
import { draftCharCount } from './previewImages';

interface DraftVariantsBarProps {
  variants: DraftVariant[];
  selectedVariantId: string | null;
  switchingVariant: boolean;
  disabled: boolean;
  inline?: boolean;
  pending: boolean;
  onSelectVariant: (variantId: string) => Promise<boolean>;
}

function openingExcerpt(markdown: string): string {
  const characters = Array.from(markdown.trim());
  return characters.length > 180 ? `${characters.slice(0, 180).join('')}…` : markdown.trim();
}

function qualityPillClasses(grade: string): string {
  if (grade === 'A+' || grade === 'A') {
    return 'border-[#c4dddd] bg-[#edf5f5] text-[#016a71]';
  }
  if (grade === 'B') {
    return 'border-[#e2d4b7] bg-[#f7f2e7] text-[#8a5a18]';
  }
  return 'border-[#dec7ba] bg-[#f7f0eb] text-[#9a3412]';
}

export function DraftVariantsBar({
  variants,
  selectedVariantId,
  switchingVariant,
  disabled,
  inline = false,
  pending,
  onSelectVariant,
}: DraftVariantsBarProps) {
  const [comparisonOpen, setComparisonOpen] = useState(false);
  const [switchFailed, setSwitchFailed] = useState(false);
  const comparisonRef = useRef<HTMLDialogElement>(null);
  const activeVariant = variants.find((variant) => variant.id === selectedVariantId);

  useEffect(() => {
    const dialog = comparisonRef.current;
    if (comparisonOpen && dialog && !dialog.open) dialog.showModal();
    if (!comparisonOpen && dialog?.open) dialog.close();
  }, [comparisonOpen]);

  return (
    <div
      className={
        inline
          ? 'flex flex-wrap items-center gap-2'
          : 'flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-[#e5e3de] bg-[#faf8f5] px-4 py-2 sm:px-6'
      }
    >
      <div aria-label="初稿方案" role="group" className="flex flex-wrap items-center gap-1">
        {(pending ? DRAFT_VARIANT_SLOTS : variants).map(({ id, label }) => {
          const variant = variants.find(v => v.id === id);
          if (!variant) return (
            <span key={id} className="inline-flex items-center gap-1 rounded-full border border-dashed border-[#d1d1cd] px-2 py-0.5 text-[12px] text-[#72706b]">
              <Loader2 size={12} className="animate-spin" aria-hidden />
              {label}<span className="sr-only">生成中</span>
            </span>
          );
          const active = variant.id === selectedVariantId;
          return (
            <button
              key={variant.id}
              type="button"
              title={variant.angle_summary}
              aria-pressed={active}
              disabled={disabled}
              onClick={() => void onSelectVariant(variant.id)}
              className={`rounded-full border px-2.5 py-0.5 text-[12px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 disabled:opacity-60 ${
                active
                  ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                  : 'border-[#d1d1cd] bg-[#fdfbfa] text-[#72706b] hover:bg-[#f2efe9] hover:text-[#27251e]'
              }`}
            >
              {variant.label.split('·')[0].trim()}
            </button>
          );
        })}
      </div>
      {!inline ? (
        <p className="order-last basis-full truncate text-[12px] text-[#72706b] sm:order-none sm:min-w-0 sm:flex-1 sm:basis-0">
          {switchingVariant ? '正在切换方案…' : activeVariant?.angle_summary}
        </p>
      ) : switchingVariant ? (
        <span className="text-[11px] text-[#92918b]">切换中…</span>
      ) : null}
      {variants.length > 1 && (
        <button
          type="button"
          disabled={switchingVariant}
          onClick={() => {
            setSwitchFailed(false);
            setComparisonOpen(true);
          }}
          className="text-[12px] font-normal text-[#72706b] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#27251e] disabled:opacity-50"
        >
          对比方案
        </button>
      )}

      <dialog
        ref={comparisonRef}
        aria-labelledby="studio-variant-comparison-title"
        onCancel={(event) => {
          event.preventDefault();
          setComparisonOpen(false);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) setComparisonOpen(false);
        }}
        className="fixed inset-0 m-auto max-h-[90vh] w-[94vw] max-w-5xl overflow-hidden rounded-[16px] border border-[#d1d1cd] bg-[#faf8f5] p-0 text-[#27251e] backdrop:bg-[#27251e]/25"
      >
        {comparisonOpen && (
          <div className="flex max-h-[90vh] flex-col">
            <header className="flex shrink-0 items-center justify-between gap-2 border-b border-[#e5e3de] px-4 py-3 sm:px-6">
              <h3 id="studio-variant-comparison-title" className="text-[16px] font-medium">
                对比 {variants.length} 套初稿方案
              </h3>
              <Button
                variant="ghost"
                size="xs"
                icon={<X className="h-4 w-4" />}
                aria-label="关闭方案对比"
                onClick={() => setComparisonOpen(false)}
              />
            </header>
            {switchFailed && (
              <p role="alert" className="border-b border-[#e5e3de] px-4 py-2 text-[13px] text-[#72706b] sm:px-6">
                方案切换失败，请重试。
              </p>
            )}
            <div className="grid auto-cols-[minmax(15rem,1fr)] grid-flow-col items-stretch gap-3 overflow-auto p-4 sm:p-6">
              {variants.map((variant) => {
                const active = variant.id === selectedVariantId;
                const excerpt = openingExcerpt(variant.content_markdown);
                const charCount = draftCharCount(variant.content_markdown);
                return (
                  <section
                    key={variant.id}
                    className={`flex min-w-0 flex-col rounded-[12px] border bg-[#fdfbfa] p-4 ${
                      active ? 'border-[#016a71]' : 'border-[#d1d1cd]'
                    }`}
                  >
                    <header className="space-y-2 border-b border-[#e5e3de] pb-3">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <h4 className={`text-[13px] font-medium ${active ? 'text-[#016a71]' : 'text-[#27251e]'}`}>
                          {variant.label}
                        </h4>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] tabular-nums text-[#72706b]">
                            {charCount.toLocaleString('zh-CN')} 字
                          </span>
                          {variant.quality_report && (
                            <span
                              className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-medium tabular-nums ${qualityPillClasses(variant.quality_report.grade)}`}
                            >
                              质检 {variant.quality_report.overall_score} · {variant.quality_report.grade}
                            </span>
                          )}
                        </div>
                      </div>
                      <p className="text-[12px] leading-relaxed text-[#72706b]">{variant.angle_summary}</p>
                    </header>
                    <h5 className="my-3 break-words text-[17px] font-medium leading-snug text-[#27251e]">{variant.title}</h5>
                    {variant.outline.length > 0 && (
                      <div className="mb-3 space-y-1.5">
                        <p className="text-[12px] font-medium text-[#27251e]">大纲</p>
                        <ol className="list-decimal space-y-1 pl-5 text-[12px] leading-relaxed text-[#72706b]">
                          {variant.outline.map((item, index) => <li key={index} className="break-words">{item}</li>)}
                        </ol>
                      </div>
                    )}
                    <div className="mb-4 space-y-1.5">
                      <p className="text-[12px] font-medium text-[#27251e]">正文开头</p>
                      <p className="whitespace-pre-wrap break-words rounded-[8px] bg-[#f4f1ea] p-3 text-[12px] leading-relaxed text-[#72706b]">
                        {excerpt || '正文暂为空'}
                      </p>
                    </div>
                    <Button
                      variant={active ? 'outline' : 'primary'}
                      size="sm"
                      disabled={active || disabled}
                      className="mt-auto w-full"
                      onClick={async () => {
                        setSwitchFailed(false);
                        if (await onSelectVariant(variant.id)) {
                          setComparisonOpen(false);
                        } else {
                          setSwitchFailed(true);
                        }
                      }}
                    >
                      {active ? '当前方案' : '采用此方案'}
                    </Button>
                  </section>
                );
              })}
            </div>
          </div>
        )}
      </dialog>
    </div>
  );
}
