import type { WeChatExportResult } from '@/shared/types';

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function isSafeWechatImageUrl(url: string): boolean {
  const trimmed = url.trim();
  return /^(https?:\/\/[^\s<>"]+|data:image\/(?:png|jpeg|jpg|webp|svg\+xml);base64,[A-Za-z0-9+/=]+)$/i.test(
    trimmed,
  );
}

function renderInlineWechatHtml(text: string): string {
  let out = escapeHtml(text);
  // Inline code
  out = out.replace(
    /`([^`]+)`/g,
    '<code style="background:#f1f5f9;color:#334155;padding:2px 6px;border-radius:4px;font-size:13px;font-family:Menlo,Consolas,monospace;">$1</code>',
  );
  // Bold
  out = out.replace(
    /\*\*([^*]+)\*\*/g,
    '<strong style="color:#0f172a;font-weight:700;">$1</strong>',
  );
  // Italic
  out = out.replace(
    /\*([^*]+)\*/g,
    '<em style="color:#334155;font-style:italic;">$1</em>',
  );
  // Markdown links [label](url)
  out = out.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" style="color:#4f46e5;text-decoration:underline;">$1</a>',
  );
  // Inline citation markers [1], [2]
  out = out.replace(
    /\[(\d+)\]/g,
    '<sup style="color:#4f46e5;font-weight:600;margin:0 2px;font-size:11px;">[$1]</sup>',
  );
  return out;
}

/**
 * Convert article Markdown into clean inline-styled HTML suitable for pasting
 * directly into the WeChat Official Account (微信公众号) rich-text editor.
 */
export function convertMarkdownToWechatHtml(
  title: string,
  markdown: string,
): WeChatExportResult {
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  const htmlParts: string[] = [];
  let inUl = false;
  let inOl = false;

  const closeLists = () => {
    if (inUl) {
      htmlParts.push('</ul>');
      inUl = false;
    }
    if (inOl) {
      htmlParts.push('</ol>');
      inOl = false;
    }
  };

  htmlParts.push(
    '<section style="font-family:-apple-system,BlinkMacSystemFont,\'PingFang SC\',\'Hiragino Sans GB\',\'Microsoft YaHei\',sans-serif;font-size:15px;line-height:1.8;color:#1e293b;letter-spacing:0.3px;">',
  );

  if (title.trim()) {
    htmlParts.push(
      `<h1 style="font-size:21px;font-weight:700;color:#0f172a;line-height:1.45;margin:0 0 18px 0;">${escapeHtml(title.trim())}</h1>`,
    );
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      closeLists();
      continue;
    }

    if (/^---+$/.test(trimmed) || /^\*\*\*+$/.test(trimmed)) {
      closeLists();
      htmlParts.push(
        '<hr style="border:none;border-top:1px solid #e2e8f0;margin:20px 0;" />',
      );
      continue;
    }

    if (trimmed.startsWith('### ')) {
      closeLists();
      htmlParts.push(
        `<h3 style="font-size:16px;font-weight:700;color:#0f172a;margin:20px 0 10px 0;line-height:1.5;">${renderInlineWechatHtml(trimmed.slice(4))}</h3>`,
      );
      continue;
    }

    if (trimmed.startsWith('## ')) {
      closeLists();
      htmlParts.push(
        `<h2 style="font-size:18px;font-weight:700;color:#0f172a;margin:24px 0 12px 0;padding-left:10px;border-left:4px solid #4f46e5;line-height:1.45;">${renderInlineWechatHtml(trimmed.slice(3))}</h2>`,
      );
      continue;
    }

    if (trimmed.startsWith('# ')) {
      closeLists();
      const headingText = trimmed.slice(2).trim();
      // Avoid repeating the top H1 if markdown starts with the same title
      if (headingText !== title.trim()) {
        htmlParts.push(
          `<h2 style="font-size:19px;font-weight:700;color:#0f172a;margin:24px 0 12px 0;line-height:1.45;">${renderInlineWechatHtml(headingText)}</h2>`,
        );
      }
      continue;
    }

    if (trimmed.startsWith('> ')) {
      closeLists();
      htmlParts.push(
        `<blockquote style="margin:14px 0;padding:12px 14px;background:#f8fafc;border-left:3px solid #6366f1;color:#475569;font-size:14px;line-height:1.75;border-radius:0 6px 6px 0;">${renderInlineWechatHtml(trimmed.slice(2))}</blockquote>`,
      );
      continue;
    }

    const imgMatch = trimmed.match(/^!\[([^\]]*)\]\((\S+)\)$/);
    if (imgMatch) {
      closeLists();
      const imgAlt = imgMatch[1].trim();
      const imgUrl = imgMatch[2].trim();
      if (isSafeWechatImageUrl(imgUrl)) {
        const captionHtml = imgAlt
          ? `<figcaption style="margin-top:8px;font-size:12px;color:#72706b;">${escapeHtml(imgAlt)}</figcaption>`
          : '';
        htmlParts.push(
          `<figure style="margin:20px 0;text-align:center;"><img src="${escapeHtml(imgUrl)}" alt="${escapeHtml(imgAlt || '文章配图')}" style="max-width:100%;height:auto;border-radius:8px;display:block;margin:0 auto;" />${captionHtml}</figure>`,
        );
      }
      continue;
    }

    const ulMatch = trimmed.match(/^[-*+]\s+(.+)$/);
    if (ulMatch) {
      if (inOl) {
        htmlParts.push('</ol>');
        inOl = false;
      }
      if (!inUl) {
        htmlParts.push(
          '<ul style="margin:12px 0;padding-left:20px;color:#1e293b;">',
        );
        inUl = true;
      }
      htmlParts.push(
        `<li style="margin:6px 0;line-height:1.75;">${renderInlineWechatHtml(ulMatch[1])}</li>`,
      );
      continue;
    }

    const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
    if (olMatch) {
      if (inUl) {
        htmlParts.push('</ul>');
        inUl = false;
      }
      if (!inOl) {
        htmlParts.push(
          '<ol style="margin:12px 0;padding-left:20px;color:#1e293b;">',
        );
        inOl = true;
      }
      htmlParts.push(
        `<li style="margin:6px 0;line-height:1.75;">${renderInlineWechatHtml(olMatch[1])}</li>`,
      );
      continue;
    }

    closeLists();
    htmlParts.push(
      `<p style="margin:0 0 14px 0;line-height:1.8;color:#1e293b;">${renderInlineWechatHtml(trimmed)}</p>`,
    );
  }

  closeLists();

  htmlParts.push('</section>');
  const plainLines = [title.trim(), '', markdown.trim()];

  return {
    title: title.trim() || '未命名初稿',
    html: htmlParts.join('\n'),
    plain_text: plainLines.join('\n'),
  };
}

/**
 * Copy WeChat HTML + plain text to system clipboard using ClipboardItem,
 * with graceful fallback to writeText / textarea copy.
 */
export async function copyWechatRichText(
  html: string,
  plainText: string,
): Promise<'rich' | 'plain'> {
  if (
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof ClipboardItem !== 'undefined' &&
    typeof navigator.clipboard.write === 'function'
  ) {
    try {
      const htmlBlob = new Blob([html], { type: 'text/html' });
      const textBlob = new Blob([plainText], { type: 'text/plain' });
      const item = new ClipboardItem({
        'text/html': htmlBlob,
        'text/plain': textBlob,
      });
      await navigator.clipboard.write([item]);
      return 'rich';
    } catch {
      // Fall through to plain text fallback
    }
  }

  if (
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === 'function'
  ) {
    await navigator.clipboard.writeText(plainText);
    return 'plain';
  }

  // Last-resort DOM fallback for non-HTTPS contexts
  const textarea = document.createElement('textarea');
  textarea.value = plainText;
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.focus();
  textarea.select();
  document.execCommand('copy');
  document.body.removeChild(textarea);
  return 'plain';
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
