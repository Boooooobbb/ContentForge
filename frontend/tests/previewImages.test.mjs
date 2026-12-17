import assert from 'node:assert/strict';
import test from 'node:test';
import { insertImage, lastImageRemoved, removeOrMoveImage } from '../src/modules/studio/components/previewImages.ts';

test('prepare undo only for the last occurrence of an owned original', () => {
  const path = '/api/v1/studio/articles/38/assets/' + 'd'.repeat(64);
  const body = '![表格](https://example.org' + path + ')';
  const article = { id: 38, content_markdown: body, selected_variant_id: 'var_2',
    draft_variants: [{ id: 'var_2', content_markdown: body }] };
  assert.equal(lastImageRemoved(article, ''), path);
  assert.equal(lastImageRemoved(article, '文字\n\n' + body), undefined);
  assert.equal(lastImageRemoved({ ...article, id: 39 }, ''), undefined);
  article.draft_variants.push({ id: 'var_1', content_markdown: body });
  assert.equal(lastImageRemoved(article, ''), undefined);
  const generated = '/api/v1/studio/articles/38/images/img_x';
  assert.equal(lastImageRemoved({ ...article, content_markdown: '![](' + generated + ')' }, ''), generated);
});

const img = '![示意](https://example.org/1.jpg)';
const at = text => ({ offset: text.indexOf(img), text: img });

for (const eol of ['\n', '\r\n']) {
  const body = (...blocks) => blocks.join(eol + eol);
  const start = '正文 🍎';
  const heading = '## 说明';
  const tail = '- 保留列表';
  const original = body(start, heading, tail);
  const draft = body(start, img, heading, tail);
  test('insert before heading and undo with ' + JSON.stringify(eol), () => {
    assert.equal(insertImage(original, original.indexOf(heading), img), draft);
    assert.equal(removeOrMoveImage(draft, at(draft)), original);
    assert.equal(insertImage('', 0, img), img);
  });
  test('move up, down, to the end, and back ' + JSON.stringify(eol), () => {
    assert.equal(removeOrMoveImage(draft, at(draft), 0), body(img, original));
    assert.equal(removeOrMoveImage(draft, at(draft), draft.indexOf(tail)), body(start, heading, img, tail));
    const end = removeOrMoveImage(draft, at(draft), draft.length);
    assert.equal(end, body(original, img));
    assert.equal(removeOrMoveImage(end, at(end), end.indexOf(heading)), draft);
    assert.equal(removeOrMoveImage(draft, at(draft), draft.indexOf(heading)), draft);
  });
  test('only move the targeted occurrence ' + JSON.stringify(eol), () => {
    const both = body(img, start, img, tail);
    const second = { ...at(both), offset: both.lastIndexOf(img) };
    assert.equal(removeOrMoveImage(both, second, both.length), body(img, start, tail, img));
    assert.equal(removeOrMoveImage(original, second, 0), original);
  });
}
