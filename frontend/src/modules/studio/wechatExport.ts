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
