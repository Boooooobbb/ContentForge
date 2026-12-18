import assert from 'node:assert/strict';
import test from 'node:test';
import { copyAndOpenWechat } from '../src/modules/studio/wechatExport.ts';

const article = { title: '标题', html: '<p>正文</p>', plain_text: '正文' };
const current = () => true;

function browser(t) {
  const events = [];
  const tab = {
    document: { body: {} },
    opener: {},
    location: { replace: url => events.push(url) },
    close: () => events.push('close'),
  };
  const clipboard = {
    async write([item]) {
      events.push('write');
      const [html, text] = await Promise.all([item['text/html'], item['text/plain']]);
      events.push(await html.text(), await text.text());
    },
    async writeText(text) { events.push(text); },
  };
  const win = { open: url => { events.push(url); return tab; } };
  const globals = {
    window: win, navigator: { clipboard }, document: { hasFocus: current },
    ClipboardItem: class { constructor(data) { Object.assign(this, data); } },
  };
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, key, original);
      else delete globalThis[key];
    });
  }
  return { win, tab, clipboard, events };
}

test('reserves a tab during the click and opens WeChat only after copying both formats', async t => {
  const { events, tab } = browser(t);
  const result = copyAndOpenWechat(async () => article, current);
  assert.deepEqual(events, ['write', 'about:blank']);
  assert.equal(tab.opener, null);
  assert.deepEqual(await result, { rich: true, opened: true });
  assert.deepEqual(events, ['write', 'about:blank', article.html, article.plain_text, 'https://mp.weixin.qq.com/']);
});

test('a blocked popup still copies the body and requests a manual link', async t => {
  const { win, events } = browser(t);
  win.open = () => null;
  assert.deepEqual(await copyAndOpenWechat(async () => article, current), { rich: true, opened: false });
  assert.deepEqual(events, ['write', article.html, article.plain_text]);
});

test('plain text browsers keep focus until the write completes', async t => {
  const { clipboard, events } = browser(t);
  delete clipboard.write;
  assert.deepEqual(await copyAndOpenWechat(async () => article, current), { rich: false, opened: true });
  assert.deepEqual(events, [article.plain_text, 'about:blank', 'https://mp.weixin.qq.com/']);
});

test('save failure or switching articles closes the tab without copying or navigating', async t => {
  const { events } = browser(t);
  await assert.rejects(copyAndOpenWechat(async () => { throw new Error('保存失败'); }, current), /保存失败/);
  await assert.rejects(copyAndOpenWechat(async () => article, () => false), /选题已更换/);
  assert.deepEqual(events, ['write', 'about:blank', 'close', 'write', 'about:blank', 'close']);
});

test('clipboard failure closes the pending tab and reports an error', async t => {
  const { clipboard, events } = browser(t);
  clipboard.write = clipboard.writeText = async () => { throw new Error('denied'); };
  await assert.rejects(copyAndOpenWechat(async () => article, current), /复制失败/);
  assert.deepEqual(events, ['about:blank', 'close']);
});
