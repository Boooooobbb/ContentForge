import { useEffect, useRef, useState } from 'react';
import { apiRequest } from '@/shared/api';
import { invalidateCache } from '@/shared/cache';
import { cachedStory, loadStory, ReportList, SelectReports, type ImagePick, type Story } from '@/shared/StoryDialog';
import type { CitationItem, Material, TopicBriefing } from '@/shared/types';

export function getStudioEventId(topic: TopicBriefing | null) {
  return topic?.materials.find(m => m.url?.startsWith('https://aihot.news/items/'))?.id;
}

// AIHOT returns newest first. Keep every explicit pick, even older reports from one outlet.
function reportsBySource(reports: Story['reports'], keys: string[]) {
  const seen = new Set(reports.filter(r => keys.includes(r.key)).map(r => r.source));
  return reports.filter(report => {
    if (keys.includes(report.key)) return true;
    if (seen.has(report.source)) return false;
    seen.add(report.source);
    return true;
  });
}

export function useStudioReports(id: number | undefined, initialKeys?: string[]) {
  const [keys, updateKeys] = useState<string[]>(initialKeys ?? []);
  const [images, setImages] = useState<ImagePick[]>([]);
  const [story, setStory] = useState<Story | null>(() => id ? cachedStory(id) : null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const path = '/sources/materials/' + id;
  const [eventId, setEventId] = useState(id);

  if (id !== eventId) {
    setEventId(id);
    updateKeys(initialKeys ?? []);
    setImages([]);
    setAttempt(0);
    setStory(id ? cachedStory(id) : null);
    setError('');
  }

  function setKeys(next: string[]) {
    updateKeys(next);
    setImages(prev => prev.filter(item => next.includes(item.reportKey)));
  }

  function toggleImage(pick: ImagePick) {
    setImages(prev => prev.some(item => item.id === pick.id)
      ? prev.filter(item => item.id !== pick.id)
      : [...prev, pick]);
  }

  useEffect(() => {
    if (!id) return;
    let current = true;
    loadStory(id, attempt > 0).then(data => {
      if (current) setStory(data);
    }).catch(e => {
      if (current) setError(e instanceof Error ? e.message : '报道加载失败');
    });
    return () => { current = false; };
  }, [id, attempt]);

  function retry() {
    setStory(null);
    for (const key of keys) invalidateCache('aihot:report:' + key);
    setError('');
    setAttempt(a => a + 1);
  }

  async function resolve() {
    if (!story || keys.some(key => !story.reports.some(r => r.key === key))) {
      throw new Error('报道列表未就绪或已变化，请在参考素材中重新选择。');
    }
    const reports = await apiRequest<Material[]>(path + '/reports', {
      method: 'POST', body: JSON.stringify(keys),
    });
    invalidateCache('sources:');
    invalidateCache('studio:');
    return reports.map(r => r.id);
  }

  return { story, keys, setKeys, images, toggleImage, clearImages: () => setImages([]), error, retry, resolve };
}

export function StudioReports({ timeline, citations, disabled, active, token }: {
  timeline: ReturnType<typeof useStudioReports>;
  citations: CitationItem[];
  disabled: boolean;
  active: number | null;
  token: number;
}) {
  const { story, keys, setKeys, images, toggleImage, clearImages, error, retry } = timeline;
  const [showAll, setShowAll] = useState(false);
  const reports = story?.reports ?? [];
  const visible = showAll ? reports : reportsBySource(reports, keys);
  const hasMore = new Set(reports.map(r => r.source)).size < reports.length;
  const current = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    if (active != null) current.current?.scrollIntoView({ block: 'center' });
  }, [active, token]);
  const missing = story && keys.some(k => !story.reports.some(r => r.key === k));
  return (
    <section data-report-scroll aria-label="同一事件的报道" className="h-full overflow-y-auto px-3.5 pb-4 text-xs text-stone-600">
      <div className="sticky top-0 z-20 space-y-2 border-b border-[#e5e3de] bg-[#faf8f5] py-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[13px] font-medium text-stone-800">同一事件 · 各家报道</h3>
          <div className="flex gap-3 text-teal-800">
            {story && <a href={story.url} target="_blank" rel="noreferrer" className="hover:underline">AIHOT 事件页 ↗</a>}
            <button onClick={retry} disabled={disabled || (!story && !error)} className="hover:underline disabled:opacity-50">刷新</button>
          </div>
        </div>
        {story && (
          <>
            <div className="flex justify-between gap-1 tabular-nums">
              <span>{story.source_count} 个信源 · {story.report_count} 篇报道</span>
              <div className="flex gap-2">
                <span aria-live="polite">已选 {keys.length} / {visible.length}</span>
                <SelectReports reports={visible} keys={keys} setKeys={setKeys} disabled={disabled} />
              </div>
            </div>
            <div className="flex justify-between gap-1 text-stone-500">
              <span>{story.report_count > reports.length && `最新 ${reports.length} 篇 · `}北京时间</span>
              {hasMore && (
                <button className="text-teal-800 hover:underline" aria-expanded={showAll} onClick={() => setShowAll(!showAll)}>
                  {showAll ? '按信源精简' : `查看全部 ${reports.length} 篇`}
                </button>
              )}
            </div>
            <div className="flex items-center justify-between gap-1">
              {keys.length ? (
                <span aria-live="polite">随初稿插入 {images.length} / 12 张原图</span>
              ) : <span className="text-stone-500">勾选报道后可挑选原图</span>}
              {!!images.length && <button className="text-teal-800 hover:underline" disabled={disabled} onClick={clearImages}>清空选图</button>}
            </div>
            {!!images.length && <p className="text-[11px] text-stone-500">使用媒体外链，发布前请核对图片及使用授权。</p>}
          </>
        )}
        {missing && <button disabled={disabled} className="text-red-700" onClick={() => setKeys([])}>所选报道已变化，点击清空重选</button>}
      </div>
      {citations.length > 0 && (
        <div className="space-y-2 border-b py-3">
          <h4 className="font-semibold">当前稿件引用</h4>
          {!keys.length && <p>未另选报道时，重写沿用当前引用。</p>}
          {citations.map(c => (
            <a key={c.ref_index} ref={active === c.ref_index ? current : null}
              className={'block rounded p-1 hover:underline ' + (active === c.ref_index ? 'bg-teal-100' : '')}
              href={c.url} target="_blank" rel="noreferrer">
              [{c.ref_index}] {c.source_name} · {c.title} ↗
            </a>
          ))}
        </div>
      )}
      {story ? (
        <ReportList reports={visible} keys={keys} setKeys={setKeys} pending={disabled}
          picker={{ selected: images, toggle: toggleImage, disabled }} />
      ) : (
        <p role="status" className="py-4 leading-5">{error || '正在读取 AIHOT 事件报道…'}</p>
      )}
    </section>
  );
}
