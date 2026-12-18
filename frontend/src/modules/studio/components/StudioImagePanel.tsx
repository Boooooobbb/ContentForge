import { useRef, useState } from 'react';
import { apiRequest } from '@/shared/api';
import { ZoomImage } from '@/shared/components/ZoomImage';
import {
  ArrowDownToLine,
  ArrowUpToLine,
  Check,
  Copy,
  ImagePlus,
  Search,
  Sparkles,
} from 'lucide-react';
import { Button, PillChip, SectionLabel } from '@/shared/components/ui';
import type {
  ProductIcon,
  StudioGeneratedImage,
  StudioImageConfig,
} from '@/shared/types';
import type { GenerateImagePayload } from '../api';

type Candidate = ProductIcon & { preview: string };

function suggestProduct(title: string) {
  if (/\bskydive\b/i.test(title)) return 'Skydive';
  return title.match(/\b(?:ChatGPT|Claude|Gemini|DeepSeek|Grok)\b/i)?.[0] ?? '';
}

interface StudioImagePanelProps {
  articleId: number | null;
  draftTitle: string;
  draftOutline: string[];
  imageConfig: StudioImageConfig | null;
  images: StudioGeneratedImage[];
  generating: boolean;
  onGenerateImage: (payload: GenerateImagePayload) => Promise<void>;
  onInsertMarkdown: (
    markdownSnippet: string,
    placement: 'top' | 'cursor' | 'end',
  ) => void;
}

const DEFAULT_RATIOS = [
  { value: '2.35:1', label: '2.35:1 封面' },
  { value: '16:9', label: '16:9 横图' },
  { value: '4:3', label: '4:3 卡片' },
  { value: '1:1', label: '1:1 方形' },
];

const DEFAULT_STYLES = [
  { value: 'editorial_minimal', label: '编辑极简' },
  { value: 'tech_diagram', label: '信息概念图' },
  { value: 'warm_illustration', label: '暖调插画' },
  { value: 'photo_clean', label: '质感摄影' },
];

export function StudioImagePanel({
  articleId,
  draftTitle,
  draftOutline,
  imageConfig,
  images,
  generating,
  onGenerateImage,
  onInsertMarkdown,
}: StudioImagePanelProps) {
  const [prompt, setPrompt] = useState<string>('');
  const [aspectRatio, setAspectRatio] = useState<string>('16:9');
  const [style, setStyle] = useState<string>('editorial_minimal');
  const [usage, setUsage] = useState<'cover' | 'inline' | 'diagram'>('inline');
  const [altText, setAltText] = useState<string>('');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [useIcon, setUseIcon] = useState(true);
  const [product, setProduct] = useState('');
  const [icons, setIcons] = useState<Candidate[]>([]);
  const [selected, setSelected] = useState<Candidate>();
  const [searching, setSearching] = useState(false);
  const [notice, setNotice] = useState('');
  const lookup = useRef<AbortController | null>(null);
  const needsIcon = usage === 'cover' && useIcon;

  function resetSearch(value: string) {
    lookup.current?.abort();
    setProduct(value);
    setSelected(undefined);
    setIcons([]);
    setNotice('');
    setSearching(false);
  }

  async function searchIcon(value: string) {
    const name = value.trim();
    resetSearch(name);
    if (!name) return;
    const controller = new AbortController();
    lookup.current = controller;
    setSearching(true);
    try {
      const items = await apiRequest<Candidate[]>('/studio/cover-icons?product=' + encodeURIComponent(name),
        { signal: controller.signal });
      if (controller.signal.aborted) return;
      setIcons(items);
      if (items.length === 1 && items[0].verified) setSelected(items[0]);
      else setNotice(items.length ? '请核对发布者，再选择图标。' : '未找到图标，请换个产品名或关闭图标。');
    } catch (err) {
      if (!controller.signal.aborted) setNotice(err instanceof Error ? err.message : '图标搜索失败');
    } finally {
      if (!controller.signal.aborted) setSearching(false);
    }
  }

  const ratioOptions = imageConfig?.supported_ratios ?? DEFAULT_RATIOS;
  const styleOptions = imageConfig?.supported_styles ?? DEFAULT_STYLES;
  const isLiveApi = Boolean(imageConfig?.configured);

  const applyQuickPreset = (presetType: 'cover' | 'inline' | 'diagram') => {
    const cleanTitle = (draftTitle || 'AI 工作流实践').trim();
    const outlineCue = draftOutline.slice(0, 2).join('、') || '核心流程与方法';
    if (presetType === 'cover') {
      setUseIcon(true);
      void searchIcon(suggestProduct(cleanTitle));
      setUsage('cover');
      setAspectRatio('2.35:1');
      setStyle('editorial_minimal');
      setAltText(`${cleanTitle.slice(0, 24)}封面`);
      setPrompt(
        `公众号头条横版封面图，主题：${cleanTitle}。暖纸张极简编辑审美，干净构图留出视觉呼吸感，不包含乱码文字。`,
      );
      return;
    }
    if (presetType === 'diagram') {
      setUsage('diagram');
      setAspectRatio('4:3');
      setStyle('tech_diagram');
      setAltText(`${cleanTitle.slice(0, 20)}流程示意`);
      setPrompt(
        `围绕「${cleanTitle}」与要点（${outlineCue}）的信息结构概念示意图，步骤层次清晰、几何线条克制、适合嵌入长文拆解段落。`,
      );
      return;
    }
    setUsage('inline');
    setAspectRatio('16:9');
    setStyle('warm_illustration');
    setAltText(`${cleanTitle.slice(0, 20)}插图`);
    setPrompt(
      `文章正文段落插图，表达「${cleanTitle}」的场景意象，温暖杂志插画风、自然光线、低饱和度。`,
    );
  };

  const handleSubmit = async () => {
    if (!prompt.trim() || generating || (needsIcon && !selected)) return;
    await onGenerateImage({
      article_id: articleId,
      cover_icon_id: needsIcon ? selected?.id : undefined,
      prompt: prompt.trim(),
      style,
      aspect_ratio: aspectRatio,
      usage,
      alt_text: altText.trim(),
    });
  };

  const handleCopyMarkdown = async (item: StudioGeneratedImage) => {
    if (typeof navigator !== 'undefined' && navigator.clipboard) {
      await navigator.clipboard.writeText(item.markdown_snippet);
      setCopiedId(item.id);
      window.setTimeout(() => setCopiedId(null), 1800);
    }
  };

  return (
    <div className="space-y-4">
      <button type="button" onClick={() => window.dispatchEvent(new Event('contentforge:open-settings'))}
        className="flex w-full items-center gap-2 rounded-xl border border-[#e5e3de] bg-[#fdfbfa] p-3 text-left text-xs hover:border-[#016a71]/50">
        <ImagePlus className="h-4 w-4 shrink-0 text-[#016a71]" />
        <span className="min-w-0 flex-1 truncate">{isLiveApi ? imageConfig?.model : '未配置生图 API'}</span>
        <span className="text-[#016a71]">{isLiveApi ? '设置' : '去配置'}</span>
      </button>

      {isLiveApi && <>
      {/* Prompt Builder Presets */}
      <div className="space-y-2 rounded-[12px] border border-[#e5e3de] bg-[#fdfbfa] p-3.5">
        <div className="flex items-center justify-between gap-2">
          <SectionLabel>一键带入本文画面提示</SectionLabel>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => applyQuickPreset('cover')}
            className="rounded-full border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-1 text-[11px] font-normal text-[#27251e] transition-colors hover:bg-[#f2efe9]"
          >
            公众号封面 2.35:1
          </button>
          <button
            type="button"
            onClick={() => applyQuickPreset('inline')}
            className="rounded-full border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-1 text-[11px] font-normal text-[#27251e] transition-colors hover:bg-[#f2efe9]"
          >
            正文观点插图
          </button>
          <button
            type="button"
            onClick={() => applyQuickPreset('diagram')}
            className="rounded-full border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-1 text-[11px] font-normal text-[#27251e] transition-colors hover:bg-[#f2efe9]"
          >
            流程概念图
          </button>
        </div>

        {usage === 'cover' && (
          <fieldset className="min-w-0 space-y-2 py-1" disabled={generating}>
            <label className="flex items-center justify-between text-xs font-medium text-stone-700">
              联网查找产品图标
              <input type="checkbox" checked={useIcon} className="size-4 accent-[#016a71]"
                onChange={e => setUseIcon(e.target.checked)} />
            </label>
            {useIcon && <>
              <div className="flex items-center rounded-lg border border-stone-300 bg-white focus-within:border-teal-700">
                <input value={product} aria-label="产品名" maxLength={64} placeholder="输入产品名，如 Skydive"
                  className="min-w-0 flex-1 bg-transparent px-2.5 py-2 text-xs outline-none"
                  onChange={e => resetSearch(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      void searchIcon(product);
                    }
                  }} />
                <button type="button" title="搜索图标" aria-label="搜索图标" disabled={searching || !product.trim()}
                  onClick={() => void searchIcon(product)} className="p-2 text-teal-700 disabled:opacity-40">
                  <Search size={16} />
                </button>
              </div>
              {(notice || searching) && <p role="status" className="text-xs text-stone-500">
                {searching ? '正在查找图标…' : notice}
              </p>}
              <div className="max-h-48 space-y-1 overflow-y-auto">
                {icons.map(item => (
                  <div key={item.id} className={'flex items-center gap-1 rounded-lg border px-2 ' +
                    (selected?.id === item.id ? 'border-teal-600 bg-teal-50/60' : 'border-stone-200')}>
                    <button type="button" aria-pressed={selected?.id === item.id}
                      onClick={() => { setSelected(item); setNotice(''); }}
                      className="flex min-w-0 flex-1 items-center gap-2 py-2 text-left">
                      <img src={item.preview} alt="" referrerPolicy="no-referrer" className="size-10 rounded-xl" />
                      <span className="min-w-0 flex-1 text-xs">
                        <span className="block truncate font-medium" title={item.name}>{item.name}</span>
                        <span className="block break-words text-[11px] text-stone-500">{item.publisher}</span>
                      </span>
                      {selected?.id === item.id && <Check size={14} className="shrink-0 text-teal-700" />}
                    </button>
                    {item.id === 'skydive' && (
                      <a href={item.source} target="_blank" rel="noreferrer" className="shrink-0 text-[11px] text-teal-700">
                        官网 ↗
                      </a>
                    )}
                  </div>
                ))}
              </div>
              {selected && <p className="text-[11px] text-stone-500">AI 生成背景，原图标居中合成。</p>}
            </>}
          </fieldset>
        )}
        <div className="space-y-1.5 pt-1">
          <SectionLabel>画面描述（Prompt）</SectionLabel>
          <textarea
            rows={3}
            value={prompt}
            disabled={generating}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="描述你想生成的配图画面，或点击上方快捷填充..."
            className="w-full resize-none rounded-[10px] border border-[#d1d1cd] bg-[#faf8f5]/70 px-3 py-2 text-[12px] font-normal leading-[1.55] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71]/60 focus:bg-[#fdfbfa] focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
          />
        </div>

        <div className="space-y-1.5">
          <SectionLabel>图片比例</SectionLabel>
          <div className="flex flex-wrap gap-1.5">
            {ratioOptions.map((ratio) => (
              <PillChip
                key={ratio.value}
                active={aspectRatio === ratio.value}
                onClick={() => setAspectRatio(ratio.value)}
                className="px-2 py-0.5 text-[11px]"
              >
                {ratio.value}
              </PillChip>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-1">
          <div className="space-y-1">
            <SectionLabel>视觉风格</SectionLabel>
            <select
              value={style}
              onChange={(e) => setStyle(e.target.value)}
              aria-label="视觉风格"
              className="w-full rounded-[10px] border border-[#d1d1cd] bg-[#faf8f5]/70 px-2.5 py-1.5 text-[12px] font-normal text-[#27251e] focus:border-[#016a71]/60 focus:outline-none"
            >
              {styleOptions.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <SectionLabel>图片说明（图注 Alt）</SectionLabel>
            <input
              type="text"
              value={altText}
              onChange={(e) => setAltText(e.target.value)}
              placeholder="可选：如 工作流拆解示意"
              className="w-full rounded-[10px] border border-[#d1d1cd] bg-[#faf8f5]/70 px-2.5 py-1.5 text-[12px] font-normal text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71]/60 focus:outline-none"
            />
          </div>
        </div>

        <Button
          variant="primary"
          size="sm"
          loading={generating}
          disabled={!prompt.trim() || (needsIcon && !selected)}
          icon={<Sparkles className="h-3.5 w-3.5" />}
          onClick={() => void handleSubmit()}
          className="w-full"
        >
          {needsIcon ? '生成图标封面' : '生成配图'}
        </Button>
      </div>

      </>}
      {/* Per-article Generated Images */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <SectionLabel>本篇已生成配图</SectionLabel>
          <span className="text-[11px] font-normal tabular-nums text-[#92918b]">
            {images.length} 张
          </span>
        </div>

        {images.length === 0 ? (
          <div className="rounded-[12px] border border-dashed border-[#d1d1cd] bg-[#fdfbfa] px-3.5 py-5 text-center text-[12px] font-normal text-[#92918b]">
            尚未生成配图。
          </div>
        ) : (
          <div className="space-y-3">
            <p className="text-xs leading-5 text-[#72706b]">每天清理生成已满 24 小时、仍未使用的配图。</p>
            {images.map((img) => (
              <div
                key={img.id}
                className="overflow-hidden rounded-[12px] border border-[#e5e3de] bg-[#fdfbfa]"
              >
                <div className="border-b border-[#e5e3de] bg-[#f4f1ea]/60 p-2">
                  <ZoomImage
                    src={img.image_url}
                    alt={img.alt_text}
                    className="max-h-[160px] w-full rounded-[8px] object-contain"
                  />
                </div>
                <div className="space-y-2 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-[#72706b]">
                    <span className="font-medium text-[#27251e]">
                      {img.aspect_ratio} · {img.alt_text}
                    </span>
                    <span className="rounded-full border border-[#d1d1cd] bg-[#faf8f5] px-2 py-0.5 text-[10px]">
                      {img.provider}
                    </span>
                  </div>

                  {img.cover_icon && <a className="block text-xs text-teal-700" target="_blank" rel="noreferrer"
                    href={img.cover_icon.source}>{img.cover_icon.name} · 图标来源 ↗</a>}
                  <p className="line-clamp-2 text-[11px] font-normal leading-[1.45] text-[#92918b]">
                    {img.prompt}
                  </p>

                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    <button
                      type="button"
                      onClick={() => onInsertMarkdown(img.markdown_snippet, 'top')}
                      className="inline-flex items-center gap-1 rounded-[6px] border border-[#d1d1cd] bg-[#faf8f5] px-2 py-1 text-[11px] font-normal text-[#27251e] transition-colors hover:bg-[#ece8df]"
                    >
                      <ArrowUpToLine className="h-3 w-3" />
                      插入文首
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onInsertMarkdown(img.markdown_snippet, 'cursor')
                      }
                      className="inline-flex items-center gap-1 rounded-[6px] border border-[#d1d1cd] bg-[#faf8f5] px-2 py-1 text-[11px] font-normal text-[#27251e] transition-colors hover:bg-[#ece8df]"
                    >
                      <ArrowDownToLine className="h-3 w-3" />
                      插光标处
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleCopyMarkdown(img)}
                      className="inline-flex items-center gap-1 rounded-[6px] px-2 py-1 text-[11px] font-normal text-[#72706b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e]"
                    >
                      {copiedId === img.id ? (
                        <>
                          <Check className="h-3 w-3 text-[#016a71]" />
                          已复制
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          复制 MD
                        </>
                      )}
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
