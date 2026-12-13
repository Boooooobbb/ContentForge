import { useEffect, useState } from 'react';
import { BookOpen } from 'lucide-react';
import { apiRequest } from './api';

function getProfile() {
  try {
    const key = 'contentforge.writing-profile';
    const existing = localStorage.getItem(key);
    if (existing && /^[a-f0-9]{32}$/.test(existing)) return existing;
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, '0')).join('');
    localStorage.setItem(key, id);
    return id;
  } catch {
    return undefined;
  }
}

export const memoryId = getProfile();

type Summary = {
  samples: number;
  threshold: number;
  rules: {id: string; text: string; count: number; active: boolean}[];
};

export interface FinalReport {
  title: string;
  body: string;
  variant: string;
  generation: number;
  external: boolean;
  learning: boolean;
  changes: {added_lines?: number; removed_lines?: number; before_length?: number; after_length?: number; title_changed?: boolean};
  signals: string[];
}

export interface FinalState {
  updated_at: string;
  has_draft: boolean;
  original?: {label: string; title: string; content_markdown: string} | null;
  final: FinalReport | null;
}

export function publicationMessage(report?: FinalReport) {
  if (!report) return '发布信息已保存。';
  if (!report.changes.before_length) return '终稿已保存，缺少可对比的初稿，本篇不计入学习。';
  if (!report.learning) return '终稿已保存，本篇未参与学习。';
  return report.signals.length ? '终稿已保存。发现的表达变化：' + report.signals.join('、') + '。'
    : '终稿已保存，未识别到新的表达偏好。';
}

export function WritingMemory({ templateId, enabled, onChange, disabled }: {
  templateId: number | null; enabled: boolean; onChange: (value: boolean) => void; disabled: boolean;
}) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setSummary(null);
    setFailed(false);
    if (!templateId || !memoryId) return;
    apiRequest<Summary>('/articles/writing-memory/' + templateId, {
      method: 'POST', body: JSON.stringify({memory_id: memoryId}),
    }).then(data => { if (active) setSummary(data); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [templateId]);
  if (!templateId) return null;
  const count = summary?.rules.filter(rule => rule.active).length ?? 0;
  return <div className="min-w-0 space-y-2 rounded-xl border border-[#dce5df] bg-[#f4f8f5] p-3 text-xs leading-5 text-[#616b64]">
    <label className="flex items-center gap-2 font-medium text-[#016a71]">
      <BookOpen className="h-4 w-4" /> 起草时使用写作记忆
      <input type="checkbox" className="ml-auto accent-[#016a71]" checked={enabled && !!memoryId}
        onChange={e => onChange(e.target.checked)} disabled={disabled || !memoryId} />
    </label>
    {!memoryId ? <p>浏览器存储不可用，本次无法读取偏好。</p>
      : failed ? <p>暂时无法预览写作记忆。</p>
      : !summary ? <p>读取中…</p> : <>
        <p>当前浏览器 · 同一 IP 和文体<br />近 {summary.samples} 篇终稿 · {enabled ? count + ' 条偏好生效' : '本次不使用'}</p>
        {summary.rules.length > 0 && <details>
          <summary className="cursor-pointer text-[#016a71]">查看表达偏好</summary>
          {summary.rules.map(rule => <p className="mt-2" key={rule.id}>
            <span className={rule.active ? 'text-[#016a71]' : 'text-[#827e74]'}>
              {rule.active ? '已启用' : '观察中'} · {rule.count} 篇
            </span><br />{rule.text}</p>)}
        </details>}
        <p>在「发布与复盘」确认终稿。相同改法累计 {summary.threshold} 篇后可自动启用。</p>
      </>}
  </div>;
}
