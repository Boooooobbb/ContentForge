import { GripVertical, Plus, Replace, Trash2 } from 'lucide-react';
import { Fragment, useMemo, type ReactNode } from 'react';
import { ZoomImage } from '@/shared/components/ZoomImage';
import type { ArticleAnnotation, CitationItem } from '@/shared/types';
import { resolveStudioAnnotationRange } from '../api';
import type { PreviewImage } from './previewImages';
import { useImageMove } from './useImageMove';

interface MarkdownPreviewProps {
  imageActions?: {
    disabled: boolean;
    insert: (offset: number) => void;
    move: (image: PreviewImage, offset: number) => void;
    replace: (image: PreviewImage) => void;
    remove: (image: PreviewImage) => void;
  };
  markdown: string;
  citations: CitationItem[];
  activeRefIndex: number | null;
  onCitationClick: (refIndex: number) => void;
  seamless?: boolean;
  annotations?: ArticleAnnotation[];
  activeAnnotationId?: string | null;
  onAnnotationClick?: (annotation: ArticleAnnotation) => void;
}

interface SourceLine {
  text: string;
  offset: number;
}

interface AnnotationRange {
  start: number;
  end: number;
  annotation: ArticleAnnotation;
}

type InlineOptions = Pick<MarkdownPreviewProps, 'citations' | 'activeRefIndex' | 'onCitationClick' | 'activeAnnotationId' | 'onAnnotationClick'> & {
  ranges: AnnotationRange[];
};

const INLINE_TOKEN_REGEX =
  /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https?:\/\/[^\s)]+\)|\[(\d+)\]|\*[^*]+\*)/g;

// Each rendered text span carries the offset of the matching raw Markdown run.
export function getMarkdownPreviewSelection(container: HTMLElement, selection: Selection) {
  if (selection.isCollapsed || !selection.rangeCount) return null;
  const range = selection.getRangeAt(0);
  if (!container.contains(range.startContainer) || !container.contains(range.endContainer)) return null;

  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  let start: number | undefined;
  let end: number | undefined;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const offset = node.parentElement?.dataset.markdownOffset;
    if (offset === undefined || !range.intersectsNode(node)) continue;
    const from = range.startContainer === node ? range.startOffset : 0;
    const to = range.endContainer === node ? range.endOffset : node.textContent?.length ?? 0;
    if (from >= to) continue;
    start ??= Number(offset) + from;
    end = Number(offset) + to;
  }
  return start === undefined || end === undefined ? null : { start, end };
}

function renderSourceText(
  part: string,
  offset: number,
  options: InlineOptions,
  highlight: boolean,
): ReactNode {
  const spans: ReactNode[] = [];
  const end = offset + part.length;
  let cursor = offset;

  const appendText = (from: number, to: number) => {
    if (from < to) {
      spans.push(<span key={from} data-markdown-offset={from}>{part.slice(from - offset, to - offset)}</span>);
    }
  };

  for (const range of highlight ? options.ranges : []) {
    if (range.start >= end) break;
    if (range.end <= cursor) continue;
    const from = Math.max(cursor, range.start);
    const to = Math.min(end, range.end);
    const annotation = range.annotation;
    const onClick = options.onAnnotationClick;
    appendText(cursor, from);
    spans.push(
      <mark
        key={from}
        data-markdown-offset={from}
        title={annotation.comment}
        role={onClick ? 'button' : undefined}
        tabIndex={onClick ? 0 : undefined}
        onClick={() => {
          if (window.getSelection()?.isCollapsed !== false) onClick?.(annotation);
        }}
        onKeyDown={(event) => {
          if (onClick && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault();
            onClick(annotation);
          }
        }}
        className={`cursor-pointer rounded-[3px] border-b border-dashed border-[#016a71] px-0.5 text-[#27251e] focus-visible:outline-[#016a71] ${
          options.activeAnnotationId === annotation.id ? 'bg-[#016a71]/25' : 'bg-[#016a71]/[0.12]'
        }`}
      >
        {part.slice(from - offset, to - offset)}
      </mark>,
    );
    cursor = to;
  }

  appendText(cursor, end);
  return spans;
}

function renderInlineNodes(lines: SourceLine[], options: InlineOptions): ReactNode[] {
  const text = lines.map((line) => line.text).join(' ');
  let inlineOffset = 0;
  const runs = lines.map((line) => {
    const start = inlineOffset;
    const end = start + line.text.length;
    inlineOffset = end + 1;
    return { ...line, start, end };
  });

  const renderText = (start: number, end: number, highlight = true): ReactNode[] => {
    const parts: ReactNode[] = [];
    let cursor = start;
    for (const run of runs) {
      if (run.start >= end) break;
      if (run.end <= cursor) continue;
      const from = Math.max(cursor, run.start);
      const to = Math.min(end, run.end);
      if (cursor < from) parts.push(text.slice(cursor, from));
      const offset = run.offset + from - run.start;
      parts.push(<span key={`source-${offset}`}>{renderSourceText(text.slice(from, to), offset, options, highlight)}</span>);
      cursor = to;
    }
    if (cursor < end) parts.push(text.slice(cursor, end));
    return parts;
  };

  const renderInline = (start: number, end: number): ReactNode[] => {
    const nodes: ReactNode[] = [];
    let lastIndex = start;
    for (const match of text.slice(start, end).matchAll(INLINE_TOKEN_REGEX)) {
      const index = start + match.index;
      const token = match[0];
      const tokenEnd = index + token.length;
      const refNum = match[2] === undefined ? null : Number(match[2]);
      nodes.push(...renderText(lastIndex, index));

      if (refNum !== null) {
        const citation = options.citations.find((item) => item.ref_index === refNum);
        const tooltip = citation
          ? `[${refNum}] ${citation.source_name} · ${citation.title}（点击定位左侧原文核验）`
          : `定位来源 [${refNum}]`;
        nodes.push(
          <button
            key={index}
            type="button"
            onClick={() => options.onCitationClick(refNum)}
            title={tooltip}
            className={`mx-0.5 inline-flex items-center rounded-full border px-1.5 py-0.5 align-baseline font-mono text-[11px] font-medium transition-colors ${
              options.activeRefIndex === refNum
                ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                : 'border-[#d1d1cd] bg-[#f2efe9] text-[#27251e] hover:border-[#016a71] hover:bg-[#016a71] hover:text-[#faf8f5]'
            }`}
          >
            {renderText(index, tokenEnd, false)}
          </button>,
        );
      } else if (token.startsWith('**')) {
        nodes.push(<strong key={index} className="font-medium text-[#27251e]">{renderInline(index + 2, tokenEnd - 2)}</strong>);
      } else if (token.startsWith('`')) {
        nodes.push(
          <code key={index} className="rounded-[6px] border border-[#e5e3de] bg-[#f4f1ea] px-1.5 py-0.5 font-mono text-[13px] text-[#27251e]">
            {renderText(index + 1, tokenEnd - 1)}
          </code>,
        );
      } else if (token.startsWith('[')) {
        const splitIndex = token.indexOf('](');
        nodes.push(
          <a
            key={index}
            href={token.slice(splitIndex + 2, -1)}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[#27251e] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#016a71] hover:decoration-[#016a71]"
          >
            {renderText(index + 1, index + splitIndex, false)}
          </a>,
        );
      } else {
        nodes.push(<em key={index} className="italic text-[#72706b]">{renderText(index + 1, tokenEnd - 1)}</em>);
      }

      lastIndex = tokenEnd;
    }

    nodes.push(...renderText(lastIndex, end));
    return nodes;
  };

  return renderInline(0, text.length);
}

type BlockItem =
  | { type: 'h1' | 'h2' | 'h3' | 'blockquote' | 'ul' | 'ol' | 'p'; lines: SourceLine[] }
  | { type: 'hr' }
  | ({ type: 'image'; alt: string } & PreviewImage);

function isSafeMarkdownImageUrl(url: string): boolean {
  return /^(https?:\/\/[^\s<>"]+|data:image\/(?:png|jpeg|jpg|webp|svg\+xml);base64,[A-Za-z0-9+/=]+)$/i.test(url);
}

type PositionedBlock = BlockItem & { start: number };

function parseBlocks(markdown: string): PositionedBlock[] {
  let offset = 0;
  const lines = markdown.split(/\r\n?|\n/).map((rawLine) => {
    const line = { start: offset, text: rawLine.trim(), offset: offset + rawLine.length - rawLine.trimStart().length };
    offset += rawLine.length + (markdown.startsWith('\r\n', offset + rawLine.length) ? 2 : 1);
    return line;
  });
  const blocks: PositionedBlock[] = [];
  const withoutPrefix = (line: SourceLine, length: number): SourceLine => ({
    text: line.text.slice(length),
    offset: line.offset + length,
  });
  const imagePattern = /^!\[([^\]]*)\]\((\S+)\)$/;
  const headingPattern = /^(#{1,3}) /;
  const dividerPattern = /^(---+|\*\*\*+)$/;
  const groupedBlocks = [
    { type: 'blockquote', prefix: /^> / },
    { type: 'ul', prefix: /^[-*+]\s+/ },
    { type: 'ol', prefix: /^\d+\.\s+/ },
  ] as const;

  let index = 0;
  while (index < lines.length) {
    const line = lines[index++];
    if (!line.text) continue;
    const heading = line.text.match(headingPattern);
    const image = line.text.match(imagePattern);
    const group = groupedBlocks.find(({ prefix }) => prefix.test(line.text));

    if (dividerPattern.test(line.text)) {
      blocks.push({ start: line.start, type: 'hr' });
    } else if (heading) {
      const type = heading[1].length === 3 ? 'h3' : heading[1].length === 2 ? 'h2' : 'h1';
      blocks.push({ start: line.start, type, lines: [withoutPrefix(line, heading[0].length)] });
    } else if (image) {
      if (isSafeMarkdownImageUrl(image[2])) blocks.push({ ...line, type: 'image', alt: image[1].trim(), url: image[2] });
    } else if (group) {
      let itemIndex = index - 1;
      const items: SourceLine[] = [];
      while (itemIndex < lines.length) {
        const item = lines[itemIndex];
        const prefix = item.text.match(group.prefix);
        if (!prefix) break;
        items.push(withoutPrefix(item, prefix[0].length));
        itemIndex += 1;
      }
      index = itemIndex;
      blocks.push({ start: line.start, type: group.type, lines: items });
    } else {
      const paragraph = [line];
      while (index < lines.length && lines[index].text &&
        !/^(#{1,3}\s|> |[-*+]\s|\d+\.\s|---+$|\*\*\*+$)/.test(lines[index].text) &&
        !imagePattern.test(lines[index].text)) {
        paragraph.push(lines[index++]);
      }
      blocks.push({ start: line.start, type: 'p', lines: paragraph });
    }
  }

  return blocks;
}

export function MarkdownPreview({
  markdown,
  citations,
  activeRefIndex,
  onCitationClick,
  imageActions,
  seamless = false,
  annotations,
  activeAnnotationId,
  onAnnotationClick,
}: MarkdownPreviewProps) {
  const blocks = useMemo(() => parseBlocks(markdown), [markdown]);
  const ranges = useMemo(() => (annotations ?? []).flatMap((annotation) => {
    if (annotation.status !== 'open') return [];
    const range = resolveStudioAnnotationRange(markdown, annotation);
    return range ? [{ annotation, ...range }] : [];
  }).sort((a, b) => a.start - b.start || b.end - a.end), [annotations, markdown]);

  const move = useImageMove(markdown, imageActions?.disabled ? undefined : imageActions?.move);
  if (blocks.length === 0 && !imageActions) {
    return (
      <div className={seamless
        ? 'px-2 py-12 text-center text-[14px] text-[#92918b]'
        : 'rounded-[12px] border border-dashed border-[#d1d1cd] bg-[#faf8f5] px-6 py-12 text-center text-[14px] text-[#92918b]'}>
        正文暂为空，请切换到「编辑」或「双栏对照」撰写内容。
      </div>
    );
  }

  const inlineOptions = { citations, activeRefIndex, onCitationClick, activeAnnotationId, onAnnotationClick, ranges };
  const renderBlock = (block: PositionedBlock, index: number) => {
    switch (block.type) {
      case 'h1':
        return <h1 key={index} className="text-[20px] font-medium leading-[1.35]">{renderInlineNodes(block.lines, inlineOptions)}</h1>;
      case 'h2':
        return <h2 key={index} className="mt-2 border-l-2 border-[#27251e] pl-3 text-[17px] font-medium leading-[1.4]">{renderInlineNodes(block.lines, inlineOptions)}</h2>;
      case 'h3':
        return <h3 key={index} className="mt-1 text-[15px] font-medium leading-[1.45]">{renderInlineNodes(block.lines, inlineOptions)}</h3>;
      case 'hr':
        return <hr key={index} className="my-4 border-[#e5e3de]" />;
      case 'image':
        return (
          <figure key={index} className={'group/image relative space-y-2 ' + (move.moving?.offset === block.offset ? 'opacity-50' : '')}>
            <div className="select-none overflow-hidden rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-1.5"
              onDragStart={event => event.preventDefault()}
              onPointerDown={event => {
                if (event.pointerType === 'mouse' && !(event.target as Element).closest('dialog')) {
                  move.start(event, block);
                }
              }}>
              <ZoomImage key={block.url} src={block.url} alt={block.alt || '文章配图'} className="mx-auto max-h-[420px] w-full rounded-[8px] object-contain" />
            </div>
            {imageActions && (
              <>
                <button type="button" disabled={imageActions.disabled}
                  aria-pressed={move.moving?.offset === block.offset}
                  aria-label={move.moving?.offset === block.offset ? '取消移动' : '移动图片'}
                  title="拖到段落之间，或点击后选择位置"
                  onPointerDown={event => move.start(event, block)} onClick={() => move.toggle(block)}
                  className="absolute -right-5 top-1/2 !mt-0 flex h-10 w-6 -translate-y-1/2 touch-none cursor-grab items-center justify-center rounded-lg text-stone-500 hover:bg-teal-50 hover:text-teal-700 active:cursor-grabbing sm:-right-6">
                  <GripVertical size={19} aria-hidden />
                </button>
                <div className="absolute right-3 top-3 !mt-0 flex gap-0.5 rounded-lg border border-stone-200 bg-white/95 p-0.5 shadow-sm transition-opacity [@media(hover:hover)]:opacity-0 group-hover/image:opacity-100 focus-within:opacity-100">
                  <button type="button" disabled={imageActions.disabled} onClick={() => imageActions.replace(block)}
                    title="替换图片" aria-label="替换图片" className="rounded-md p-2 text-stone-600 hover:bg-teal-50 hover:text-teal-800">
                    <Replace size={15} aria-hidden />
                  </button>
                  <button type="button" disabled={imageActions.disabled} onClick={() => imageActions.remove(block)}
                    title="删除图片" aria-label="删除图片" className="rounded-md p-2 text-stone-600 hover:bg-red-50 hover:text-red-700">
                    <Trash2 size={15} aria-hidden />
                  </button>
                </div>
              </>
            )}
            {block.alt && <figcaption className="text-center text-[12px] text-[#92918b]">{block.alt}</figcaption>}
          </figure>
        );
      case 'blockquote':
        return (
          <blockquote key={index} className="rounded-r-[12px] border-l-2 border-[#d1d1cd] bg-[#f4f1ea] px-4 py-3 text-[14px] leading-[1.6] text-[#72706b]">
            {block.lines.map((line) => <p key={line.offset}>{renderInlineNodes([line], inlineOptions)}</p>)}
          </blockquote>
        );
      case 'ul':
      case 'ol': {
        const List = block.type;
        return (
          <List key={index} className={`space-y-1.5 pl-5 ${List === 'ol' ? 'list-decimal' : 'list-disc'}`}>
            {block.lines.map((line) => <li key={line.offset}>{renderInlineNodes([line], inlineOptions)}</li>)}
          </List>
        );
      }
      case 'p':
        return <p key={index}>{renderInlineNodes(block.lines, inlineOptions)}</p>;
    }
  };

  function gap(offset: number, index: number) {
    if (!imageActions) return null;
    const active = move.highlight === offset;
    const label = move.moving ? '移动到这里' : '插入图片';
    return (
      <button type="button" disabled={imageActions.disabled}
        aria-label={label + '（位置 ' + (index + 1) + '）'} title={label}
        data-image-gap={offset}
        onClick={() => move.moving ? move.place(offset) : imageActions.insert(offset)}
        className="group relative flex h-7 w-full select-none items-center justify-center rounded text-xs text-teal-800 focus-visible:outline-teal-600">
        <span aria-hidden className={'absolute inset-x-0 border-t ' + (active ? 'border-t-2 border-teal-700'
          : move.moving ? 'border-dashed border-teal-400' : 'border-transparent group-hover:border-teal-300 group-focus-visible:border-teal-300')} />
        <span className={'relative flex h-5 items-center rounded-full border px-1 ' +
          (active ? 'border-teal-700 bg-teal-700 text-white' : move.moving ? 'border-teal-200 bg-teal-50' :
            'border-stone-200 bg-[#fdfbfa] text-stone-400 group-hover:border-teal-300 group-hover:text-teal-800 group-focus-visible:text-teal-800')}>
          {!move.moving && <Plus size={12} aria-hidden />}
          <span className={'px-1 ' + (move.moving ? '' : 'hidden group-hover:inline group-focus-visible:inline')}>{label}</span>
        </span>
      </button>
    );
  }

  return (
    <article ref={move.article} {...move.handlers} className={(imageActions ? '' : 'space-y-4 ') + (seamless
      ? 'text-[16px] font-normal leading-[1.7] text-[#27251e]'
      : 'rounded-[12px] border border-[#e5e3de] bg-[#faf8f5]/60 px-6 py-6 text-[16px] font-normal leading-[1.65] text-[#27251e]')}>
      {blocks.map((block, index) => (
        <Fragment key={index}>
          {gap(block.start, index)}
          {renderBlock(block, index)}
        </Fragment>
      ))}
      {gap(markdown.length, blocks.length)}
      {move.moving && move.highlight !== null && (
        <img aria-hidden ref={move.ghost} src={move.moving.url} alt="" referrerPolicy="no-referrer"
          className="pointer-events-none fixed left-3 top-3 z-50 h-16 w-24 rounded-lg border-2 border-teal-700 bg-white object-contain opacity-90 shadow-lg" />
      )}
    </article>
  );
}
