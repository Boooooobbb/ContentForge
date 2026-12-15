import { useEffect, useState } from 'react';
import { ExternalLink, Images, ListFilter, RefreshCw, X } from 'lucide-react';
import { apiRequest } from '@/shared/api';
import { invalidateCache } from '@/shared/cache';
import { cachedStory, loadStory, ReportList, SelectReports, type ImagePick, type Story } from '@/shared/StoryDialog';
import type { Material, TopicBriefing } from '@/shared/types';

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

export function StudioReports({ timeline, disabled }: {
  timeline: ReturnType<typeof useStudioReports>;
  disabled: boolean;
}) {
  const { story, keys, setKeys, images, toggleImage, clearImages, error, retry } = timeline;
  const [showAll, setShowAll] = useState(false);
  const reports = story?.reports ?? [];
  const visible = showAll ? reports : reportsBySource(reports, keys);
  const hasMore = new Set(reports.map(r => r.source)).size < reports.length;
  const iconButton = 'inline-flex size-8 items-center justify-center rounded-lg text-stone-500 hover:bg-stone-200/70 hover:text-teal-800 disabled:opacity-40';
  const filterLabel = showAll ? '按信源精简' : '查看全部 ' + reports.length + ' 篇报道';
  const missing = story && keys.some(k => !story.reports.some(r => r.key === k));
  return (
    <section data-report-scroll aria-label="同一事件的报道" className="h-full overflow-y-auto px-3.5 pb-4 text-xs text-stone-600">
      <div className="sticky top-0 z-20 border-b border-stone-200 bg-[#faf8f5] py-2">
        <div className="flex items-center justify-between gap-1">
          {story ? (
            <SelectReports reports={visible} keys={keys} setKeys={setKeys} disabled={disabled}
              compactLabel={showAll ? '报道' : '信源'} />
          ) : <span>参考报道</span>}
          <div className="flex items-center gap-0.5">
            {!!images.length && (
              <button type="button" title="清空选图，恢复自动配图" aria-label={'清空手选的 ' + images.length + ' 张图片'}
                className="flex h-7 items-center gap-1 rounded-full bg-teal-50 px-2 text-teal-800 hover:bg-teal-100"
                disabled={disabled} onClick={clearImages}>
                <Images size={13} />{images.length}<X size={12} />
              </button>
            )}
            {hasMore && (
              <button type="button" aria-label={filterLabel} title={filterLabel} aria-expanded={showAll}
                className={iconButton + (showAll ? '' : ' bg-teal-50 !text-teal-800')}
                onClick={() => setShowAll(!showAll)}>
                <ListFilter size={16} />
              </button>
            )}
            {story && <a href={story.url} target="_blank" rel="noreferrer" aria-label="打开 AIHOT 事件页"
              title="打开 AIHOT 事件页" className={iconButton}><ExternalLink size={15} /></a>}
            <button type="button" onClick={retry} disabled={disabled || (!story && !error)}
              title="刷新报道" aria-label="刷新报道" className={iconButton}>
              <RefreshCw size={15} className={!story && !error ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>
        {missing && <button disabled={disabled} className="text-red-700" onClick={() => setKeys([])}>所选报道已变化，点击清空重选</button>}
      </div>
      {story ? (
        <ReportList reports={visible} keys={keys} setKeys={setKeys} pending={disabled}
          picker={{ selected: images, toggle: toggleImage, disabled }} />
      ) : (
        <p role="status" className="py-4 leading-5">{error || '正在读取 AIHOT 事件报道…'}</p>
      )}
    </section>
  );
}
