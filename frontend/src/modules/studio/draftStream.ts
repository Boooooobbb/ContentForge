import type { Article, DraftVariant, StudioGeneratedImage } from '@/shared/types';

// Only new generations use these slots. Older articles keep every saved variant.
export const DRAFT_VARIANT_SLOTS = [
  { id: 'var_1', label: '方案 A' },
  { id: 'var_2', label: '方案 B' },
] as const;

type ReleasedImages = { released_images?: string[] };
type DraftEvent = { article: Article & ReleasedImages } | ({ variant: DraftVariant } & ReleasedImages)
  | { done: true } | { error: string };

export function remainingImages(images: StudioGeneratedImage[], articleId: number, released: string[]) {
  const paths = new Set(released.map(ref => `/api/v1/studio/articles/${articleId}/${ref}`));
  return images.filter(image => !paths.has(image.image_url.replace(/^https?:\/\/[^/]+/, '').split(/[?#]/, 1)[0]));
}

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
