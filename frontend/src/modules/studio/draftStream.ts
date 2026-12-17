import type { Article, DraftVariant } from '@/shared/types';

type DraftEvent = { article: Article } | { variant: DraftVariant } | { done: true } | { error: string };

export async function* readDraftEvents(response: Response) {
  if (!response.body) throw new Error('未收到稿件内容');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw new Error('生成连接中断，请在稿件列表查看已保存的方案。');
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop()!;
      for (const line of lines) {
        if (!line.trim()) continue;
        const event: DraftEvent = JSON.parse(line);
        if ('error' in event) throw new Error(event.error);
        if ('done' in event) return;
        yield event;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// A save response can cross a streamed result. Prefer saved edits for known IDs
// and keep newly arrived variants that weren't in the save response yet.
export function mergeDraftVariants(saved: DraftVariant[] = [], incoming: DraftVariant[] = []) {
  const variants = new Map(incoming.map(v => [v.id, v]));
  for (const variant of saved) variants.set(variant.id, variant);
  return [...variants.values()].sort((a, b) => a.id.localeCompare(b.id));
}
