import type { WeChatExportResult } from '@/shared/types';

export const WECHAT_MP_URL = 'https://mp.weixin.qq.com/';

async function tryCopyRichText(content: Promise<WeChatExportResult>): Promise<boolean> {
  // Start the write while the click is active. Saving and exporting can take seconds.
  const html = content.then(data => new Blob([data.html], { type: 'text/html' }));
  const text = content.then(data => new Blob([data.plain_text], { type: 'text/plain' }));
  try {
    const item = new ClipboardItem({ 'text/html': html, 'text/plain': text });
    await navigator.clipboard.write([item]);
    return true;
  } catch {
    // The browser may reject the write before it consumes the supplied promises.
    await Promise.allSettled([html, text]);
    return false;
  }
}

async function copyPlainText(plainText: string) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(plainText);
    return;
  }

  // Last-resort DOM fallback for non-HTTPS contexts
  const textarea = document.createElement('textarea');
  textarea.value = plainText;
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  try {
    textarea.focus();
    textarea.select();
    if (!document.execCommand('copy')) throw new Error('复制失败');
  } finally {
    textarea.remove();
  }
}

function reserveWechatTab() {
  let tab: Window | null = null;
  try {
    tab = window.open('about:blank', '_blank');
    if (!tab || tab.closed) return null;
    tab.opener = null;
    tab.document.title = '复制到公众号';
    tab.document.body.textContent = '正在复制正文，完成后将打开微信公众平台…';
    return tab;
  } catch {
    tab?.close();
    return null;
  }
}

export async function copyAndOpenWechat(
  prepare: () => Promise<WeChatExportResult | null>,
  isCurrent: () => boolean,
) {
  const content = prepare().then(data => {
    if (!data || !isCurrent()) throw new Error('当前选题已更换');
    return data;
  });
  const richCopy = typeof ClipboardItem !== 'undefined' && typeof navigator.clipboard?.write === 'function'
    && tryCopyRichText(content);
  // writeText needs the editor to stay focused until the text is ready.
  let tab = richCopy ? reserveWechatTab() : null;
  let opened = false;
  try {
    const [data, rich] = await Promise.all([content, richCopy]);
    if (!rich && isCurrent()) {
      if (tab && !document.hasFocus()) {
        tab.close();
        tab = null;
      }
      try {
        await copyPlainText(data.plain_text);
      } catch {
        throw new Error('正文复制失败，请允许浏览器访问剪贴板后重试。');
      }
    }
    if (!isCurrent()) return null;
    if (!richCopy) tab = reserveWechatTab();
    if (tab && !tab.closed) {
      try {
        tab.location.replace(WECHAT_MP_URL);
        opened = true;
      } catch {
        // The editor will offer a direct link if navigation is blocked.
      }
    }
    return { rich, opened };
  } finally {
    if (!opened) tab?.close();
  }
}

/**
 * Trigger a browser download of the article as `<title>.md`.
 */
export function downloadMarkdownFile(
  title: string,
  markdown: string,
): void {
  const safeTitle = (title.trim() || 'ContentForge初稿').replace(
    /[\\/:*?"<>|]/g,
    '-',
  );
  const hasHeading = markdown.trimStart().startsWith('# ');
  const sections: string[] = [];
  if (!hasHeading && title.trim()) {
    sections.push(`# ${title.trim()}`);
  }
  sections.push(markdown.trim());

  const fullContent = `${sections.join('\n\n')}\n`;
  const blob = new Blob([fullContent], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${safeTitle}.md`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}
