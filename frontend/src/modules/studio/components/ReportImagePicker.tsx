import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { loadBrief, type Story } from '@/shared/StoryDialog';
import { ZoomImage } from '@/shared/components/ZoomImage';
import type { Article } from '@/shared/types';
import { fetchReportOriginals, type ReportOriginal } from '../api';

interface Props {
  article: Article;
  checkedReports: Story['reports'];
  current?: string;
  markdown: string;
  onChoose: (url: string) => void;
  onClose: () => void;
}

function OriginalCard({ image, status, onChoose }: {
  image: ReportOriginal;
  status: string;
  onChoose: Props['onChoose'];
}) {
  const [load, setLoad] = useState<'pending' | 'ready' | 'failed'>('pending');
  return (
    <div className="flex min-w-0 flex-col rounded-xl border border-stone-200 bg-white p-2">
      <ZoomImage src={image.url} alt={image.alt || image.title}
        className="aspect-video w-full rounded-lg bg-stone-100 object-contain"
        onLoad={() => setLoad('ready')} onError={() => setLoad('failed')} />
      <div className="mt-2 truncate text-xs font-medium text-stone-800">{image.source}</div>
      <p className="mb-3 mt-1 line-clamp-2 text-xs text-stone-500" title={image.title}>{image.title}</p>
      <button type="button" disabled={!!status || load !== 'ready'} onClick={() => onChoose(image.url)}
        className="mt-auto w-full rounded-lg bg-[#016a71] py-2 text-xs font-medium text-white hover:bg-teal-800 disabled:bg-stone-100 disabled:text-stone-500">
        {status || (load === 'failed' ? '原图加载失败' : load === 'pending' ? '加载中…' : '使用此图')}
      </button>
    </div>
  );
}

export function ReportImagePicker({ article, checkedReports, current, markdown, onChoose, onClose }: Props) {
  const title = current ? '替换图片' : '插入图片';
  const dialog = useRef<HTMLDialogElement>(null);
  const [items, setItems] = useState<ReportOriginal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [source, setSource] = useState('');

  useEffect(() => {
    const modal = dialog.current!;
    modal.showModal();
    return () => modal.close();
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setError(false);
      setLoading(true);
      const originals = new Map<string, ReportOriginal>();
      function add(images: ReportOriginal[]) {
        for (const img of images) {
          if (!originals.has(img.url)) originals.set(img.url, img);
        }
        if (!cancelled) setItems([...originals.values()]);
      }
      try {
        add(await fetchReportOriginals(article));
      } catch {
        if (!cancelled) setError(true);
      }
      // Also include reports checked since drafting, without importing them or regenerating.
      const extra = checkedReports.filter(r => !article.citations.some(
        c => c.title === r.title && c.source_name === r.source,
      ));
      for (let i = 0; !cancelled && i < extra.length; i += 4) {
        await Promise.all(extra.slice(i, i + 4).map(async report => {
          try {
            const brief = await loadBrief(report.key);
            if (!cancelled) add(brief.images.map(img => ({ ...img, source: report.source, title: report.title })));
          } catch {
            if (!cancelled) setError(true);
          }
        }));
      }
      if (!cancelled) setLoading(false);
    }
    void load();
    return () => { cancelled = true; };
  }, [article, checkedReports, attempt]);

  const sources = [...new Set(items.map(img => img.source))];
  const visible = source ? items.filter(img => img.source === source) : items;
  return (
    <dialog ref={dialog} aria-label={title} onCancel={onClose}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
      className="m-auto w-[94vw] max-w-4xl overflow-hidden rounded-2xl border border-stone-200 bg-[#faf8f5] p-0 text-stone-800 shadow-xl backdrop:bg-stone-900/40">
      <div className="flex max-h-[85dvh] flex-col">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-stone-200 p-4">
          <div className="min-w-0 flex-1">
            <h3 className="text-base font-medium">{title}</h3>
            <p className="mt-1 text-xs text-stone-500">从稿件关联和当前勾选的报道中选择原图，点击图片可放大。</p>
          </div>
          <button type="button" aria-label={current ? "关闭换图面板" : "关闭插图面板"} className="rounded-lg p-2 hover:bg-stone-200" onClick={onClose}>
            <X size={18} />
          </button>
        </div>
        <div className="flex items-center justify-between gap-2 px-4 pt-3 text-xs">
          <select aria-label="按信源筛选原图" className="max-w-[65%] rounded-lg border border-stone-200 bg-white px-3 py-2"
            value={source} onChange={event => setSource(event.target.value)}>
            <option value="">全部信源</option>
            {sources.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
          <span aria-live="polite" className="text-stone-500">{loading ? '正在加载原图…' : '共 ' + visible.length + ' 张原图'}</span>
        </div>
        <div className="min-h-32 overflow-y-auto overscroll-contain p-4">
          {error && <p role="alert" className="mb-3 text-sm text-red-700">
            部分报道未能加载。<button type="button" disabled={loading} className="underline" onClick={() => setAttempt(n => n + 1)}>重试</button>
          </p>}
          {!loading && !error && !items.some(img => !markdown.includes('](' + img.url + ')')) &&
            <p className="mb-3 text-sm text-stone-600">暂无其他可用原图，可在参考素材中勾选更多报道。</p>}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
            {visible.map(img => <OriginalCard key={img.url} image={img} onChoose={onChoose}
              status={img.url === current ? '当前图片' : markdown.includes('](' + img.url + ')') ? '正文已用' : ''} />)}
          </div>
        </div>
      </div>
    </dialog>
  );
}
