import assert from 'node:assert/strict';
import test from 'node:test';
import { mergeDraftVariants, readDraftEvents } from '../src/modules/studio/draftStream.ts';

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

test('overlapping saves retain edited text and out-of-order new variants', () => {
  const saved = [{ id: 'var_2', content_markdown: '已编辑' }];
  const arrived = [{ id: 'var_2', content_markdown: '原稿' }, { id: 'var_3' }, { id: 'var_1' }];
  assert.deepEqual(mergeDraftVariants(saved, arrived), [arrived[2], saved[0], arrived[1]]);
});
