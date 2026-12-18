import assert from 'node:assert/strict';
import test from 'node:test';
import { DRAFT_VARIANT_SLOTS, mergeDraftVariants, readDraftEvents, remainingImages } from '../src/modules/studio/draftStream.ts';

test('new drafts expect only A and B, while saved articles may still include C', () => {
  assert.deepEqual(DRAFT_VARIANT_SLOTS.map(slot => slot.id), ['var_1', 'var_2']);
  const legacy = [...DRAFT_VARIANT_SLOTS, { id: 'var_3', label: '方案 C' }];
  assert.deepEqual(mergeDraftVariants(legacy), legacy);
});

test('first article is delivered before later chunks, including split UTF-8 and heartbeats', async () => {
  let stream;
  const response = new Response(new ReadableStream({ start(controller) { stream = controller; } }));
  const events = readDraftEvents(response);
  const bytes = new TextEncoder().encode('\n{"article":{"title":"初稿"}}\n');
  for (const byte of bytes) stream.enqueue(Uint8Array.of(byte));
  assert.equal((await events.next()).value.article.title, '初稿');
  stream.enqueue(new TextEncoder().encode('\n{"variant":{"id":"var_1"}}\n{"done":true}\n'));
  assert.equal((await events.next()).value.variant.id, 'var_1');
  assert.equal((await events.next()).done, true);
  stream.close();
});

test('incomplete streams and generation errors are explicit', async () => {
  const events = readDraftEvents(new Response('{"article":{"id":1}}\n'));
  assert.equal((await events.next()).value.article.id, 1);
  await assert.rejects(events.next(), /中断/);
  await assert.rejects(readDraftEvents(new Response('{"error":"超时"}\n')).next(), /超时/);
});

test('cleanup event removes only released gallery images for this article', async () => {
  const events = readDraftEvents(new Response(
    '{"variant":{"id":"var_2"},"released_images":["images/img_1","assets/old"]}\n{"done":true}\n',
  ));
  const { released_images } = (await events.next()).value;
  const images = [
    'https://example.org/api/v1/studio/articles/38/images/img_1',
    '/api/v1/studio/articles/38/assets/old?version=2',
    '/api/v1/studio/articles/39/assets/old',
    '/api/v1/studio/articles/38/images/img_10',
  ].map(image_url => ({ image_url }));
  assert.deepEqual(remainingImages(images, 38, released_images), images.slice(2));
});

test('overlapping saves retain edited text and out-of-order new variants', () => {
  const saved = [{ id: 'var_2', content_markdown: '已编辑' }];
  const arrived = [{ id: 'var_2', content_markdown: '原稿' }, { id: 'var_1' }];
  assert.deepEqual(mergeDraftVariants(saved, arrived), [arrived[1], saved[0]]);
});
