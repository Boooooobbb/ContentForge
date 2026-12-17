export function draftCharCount(markdown: string) {
  return Array.from(markdown.replace(/^!\[[^\]\n]*\]\(\S+\)$/gm, '').replace(/\s+/g, '')).length;
}

export interface PreviewImage {
  url: string;
  offset: number;
  text: string;
}

// Offsets refer to the original Markdown, including heading prefixes and CRLF.
export function insertImage(markdown: string, offset: number, image: string) {
  const newline = markdown.includes('\r\n') ? '\r\n' : '\n';
  const before = markdown.slice(0, offset);
  const after = markdown.slice(offset);
  const separator = !before || before.endsWith(newline + newline)
    ? '' : before.endsWith(newline) ? newline : newline + newline;
  return before + separator + image + (after ? newline + newline + after : '');
}

export function removeOrMoveImage(markdown: string, image: PreviewImage, target?: number) {
  const { offset, text } = image;
  if (markdown.slice(offset, offset + text.length) !== text) return markdown;
  const start = markdown.lastIndexOf('\n', offset - 1) + 1;
  const tail = markdown.slice(offset + text.length);
  const before = markdown.slice(0, start);
  const after = tail.replace(/^(?:[ \t]*\r?\n){1,2}/, '');
  const end = markdown.length - after.length;
  const remaining = after.trim() ? before + after : before.trimEnd();
  if (target === undefined) return remaining;
  if (target >= start && !markdown.slice(end, target).trim()) return markdown;
  const position = target < start ? target : target - (end - start);
  return insertImage(remaining, position, text);
}
