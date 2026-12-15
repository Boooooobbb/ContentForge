import { useEffect, useState, type FormEvent } from 'react';
import { Image, Loader2, PenTool, RotateCcw } from 'lucide-react';
import { apiRequest } from '@/shared/api';
import { invalidateCache } from '@/shared/cache';
import { Button, Modal } from '@/shared/components/ui';

const services = [
  { kind: 'writing', label: '写作', icon: PenTool, example: 'gpt-4o-mini' },
  { kind: 'image', label: '生图', icon: Image, example: 'gpt-image-1' },
] as const;
type Kind = typeof services[number]['kind'];
type Fields = { base_url: string; model: string; api_key: string };
type Settings = Record<Kind, Omit<Fields, 'api_key'> & { default_model: string }>;
const empty: Fields = { base_url: '', model: '', api_key: '' };
const endpoint = '/settings/models';
const inputClass = 'mt-1 h-10 w-full rounded-lg border border-[#d1d1cd] bg-[#fdfbfa] px-3 text-sm text-[#27251e] placeholder:text-[#99968f] focus:border-[#016a71] focus:outline-none focus:ring-2 focus:ring-[#016a71]/10';

export function ModelSettings({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [saved, setSaved] = useState<Settings>();
  const [edits, setEdits] = useState<Partial<Record<Kind, Fields | null>>>({});
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void apiRequest<Settings>(endpoint, { signal: controller.signal })
      .then(setSaved)
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, []);

  function update(kind: Kind, fields: Fields | null) {
    setError('');
    setEdits(prev => ({ ...prev, [kind]: fields }));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || !saved) return;
    setError('');
    setSaving(true);
    try {
      await apiRequest(endpoint, { method: 'PATCH', body: JSON.stringify(edits) });
      const actual = await apiRequest<Settings>(endpoint);
      for (const { kind } of services) {
        const expected = edits[kind];
        if (expected === undefined) continue;
        if (actual[kind].model !== (expected?.model.trim() ?? '') ||
            actual[kind].base_url !== (expected?.base_url.trim().replace(/\/+$/, '') ?? '')) {
          throw new Error('未能保存设置，请确认浏览器允许本站使用 Cookie。');
        }
      }
      if ('image' in edits) {
        invalidateCache('studio:ctx:');
        window.dispatchEvent(new Event('contentforge:image-config'));
      }
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存设置失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open
      title="API 设置"
      description="支持 OpenAI 兼容接口。配置加密保存在当前浏览器中。"
      size="md"
      onClose={() => { if (!saving) onClose(); }}
      footer={
        <>
          {error && <p role="alert" className="w-full text-xs text-[#9a3412]">{error}</p>}
          <Button variant="ghost" disabled={saving} onClick={onClose}>取消</Button>
          <Button type="submit" form="model-settings" loading={saving}
            disabled={!saved || !Object.keys(edits).length}>保存设置</Button>
        </>
      }
    >
      {!saved ? (!error && <Loader2 className="mx-auto h-5 w-5 animate-spin" />) : (
        <form id="model-settings" onSubmit={save} autoComplete="off"
          className="divide-y divide-[#e5e3de] text-xs text-[#72706b]">
          {services.map(({ kind, label, icon: Icon, example }) => {
            const original = saved[kind];
            const draft = edits[kind];
            const fields = draft === undefined
              ? { base_url: original.base_url, model: original.model, api_key: '' }
              : draft ?? empty;
            const keepKey = original.base_url && original.base_url === fields.base_url.trim();
            const editing = draft !== undefined && draft !== null;
            return (
              <fieldset key={kind} disabled={saving} aria-label={label + ' API'}
                className="min-w-0 space-y-3 py-5 first:pt-0 last:pb-0">
                <div className="flex items-center gap-2">
                  <Icon className="h-4 w-4 shrink-0 text-[#016a71]" />
                  <h4 className="shrink-0 text-sm font-medium text-[#27251e]">{label} API</h4>
                  <span className="truncate">
                    {draft === null || (!editing && !original.model)
                      ? '默认 · ' + original.default_model
                      : editing ? '待保存' : '自定义'}
                  </span>
                  {(original.model || editing) && (
                    <button type="button" className="ml-auto flex shrink-0 items-center gap-1 rounded px-1 py-1 hover:bg-[#ece8df] hover:text-[#016a71]"
                      onClick={() => update(kind, draft === null
                        ? { base_url: original.base_url, model: original.model, api_key: '' } : null)}>
                      <RotateCcw className="h-3 w-3" />{draft === null ? '撤销' : '恢复默认'}
                    </button>
                  )}
                </div>
                <label className="block">接口地址
                  <input className={inputClass} type="url" spellCheck={false} required={editing}
                    value={fields.base_url} placeholder="https://api.openai.com/v1"
                    onChange={e => update(kind, { ...fields, base_url: e.target.value, api_key: '' })} />
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label>模型名
                    <input className={inputClass} spellCheck={false} required={editing}
                      placeholder={example} value={fields.model}
                      onChange={e => update(kind, { ...fields, model: e.target.value })} />
                  </label>
                  <label>API Key
                    <input className={inputClass} type="password" autoComplete="new-password"
                      placeholder={keepKey ? '已设置，留空保留' : '输入密钥'}
                      value={fields.api_key} required={editing && !keepKey}
                      onChange={e => update(kind, { ...fields, api_key: e.target.value })} />
                  </label>
                </div>
              </fieldset>
            );
          })}
        </form>
      )}
    </Modal>
  );
}
