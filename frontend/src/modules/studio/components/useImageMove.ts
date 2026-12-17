import { useEffect, useRef, useState, type PointerEvent } from 'react';
import type { PreviewImage } from './previewImages';

interface Drag {
  id: number;
  x: number;
  y: number;
  image: PreviewImage;
  active: boolean;
  scroller: HTMLElement;
  gaps: HTMLElement[];
  frame?: number;
}

// Pointer capture keeps touch and mouse drags working outside the image, including
// while the preview scrolls. The same gaps are buttons for keyboard and tap placement.
export function useImageMove(markdown: string, move?: (image: PreviewImage, offset: number) => void) {
  const article = useRef<HTMLElement>(null);
  const ghost = useRef<HTMLImageElement>(null);
  const drag = useRef<Drag | null>(null);
  const suppressClick = useRef(false);
  const enabled = !!move;
  const [inserting, setInserting] = useState(false);
  const [moving, setMoving] = useState<PreviewImage | null>(null);
  const [highlight, setHighlight] = useState<number | null>(null);

  function cancel() {
    if (drag.current?.frame) cancelAnimationFrame(drag.current.frame);
    drag.current = null;
    setInserting(false);
    setMoving(null);
    setHighlight(null);
  }

  useEffect(() => {
    cancel();
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') cancel(); };
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('keydown', escape);
      if (drag.current?.frame) cancelAnimationFrame(drag.current.frame);
    };
  }, [markdown, enabled]);

  function start(event: PointerEvent<HTMLElement>, image: PreviewImage) {
    const scroller = article.current?.closest<HTMLElement>('[data-preview-scroll]');
    if (!move || !article.current || !scroller || !event.isPrimary || event.button !== 0) return;
    event.stopPropagation();
    if (drag.current) cancel();
    (event.target as Element).setPointerCapture(event.pointerId);
    drag.current = {
      id: event.pointerId, x: event.clientX, y: event.clientY, image, active: false, scroller,
      gaps: Array.from(article.current.querySelectorAll<HTMLElement>('[data-image-gap]')),
    };
  }

  function nearest(d: Drag, scroll: boolean) {
    const rect = d.scroller.getBoundingClientRect();
    if (d.x < rect.left || d.x > rect.right || d.y < rect.top - 24 || d.y > rect.bottom + 24) return null;
    if (scroll) {
      const distance = Math.max(0, d.y - rect.bottom + 60) - Math.max(0, rect.top + 60 - d.y);
      d.scroller.scrollTop += Math.round(distance / 4);
    }
    let best = Infinity;
    let offset: number | null = null;
    for (const gap of d.gaps) {
      const { top, height } = gap.getBoundingClientRect();
      const distance = Math.abs(top + height / 2 - d.y);
      if (distance < best) {
        offset = Number(gap.dataset.imageGap);
        best = distance;
      }
    }
    return offset;
  }

  function animate() {
    const d = drag.current;
    if (!d?.active) return;
    if (ghost.current) ghost.current.style.transform = 'translate(' + d.x + 'px,' + d.y + 'px)';
    setHighlight(nearest(d, true));
    d.frame = requestAnimationFrame(animate);
  }

  function pointerMove(event: PointerEvent) {
    const d = drag.current;
    if (!d || d.id !== event.pointerId) return;
    if (!d.active && Math.hypot(event.clientX - d.x, event.clientY - d.y) < 5) return;
    d.x = event.clientX;
    d.y = event.clientY;
    if (!d.active) {
      d.active = true;
      suppressClick.current = true;
      setInserting(false);
      setMoving(d.image);
      animate();
    }
  }

  function finish(event: PointerEvent) {
    const d = drag.current;
    if (!d || d.id !== event.pointerId) return;
    if (!d.active) {
      // Leave tap-to-place mode intact until the handle's click toggles it.
      drag.current = null;
      return;
    }
    const offset = nearest({ ...d, x: event.clientX, y: event.clientY }, false);
    cancel();
    if (offset !== null) move?.(d.image, offset);
  }

  return {
    article, ghost, moving, highlight, inserting, cancel,
    toggleInsert: () => {
      cancel();
      setInserting(!inserting);
    },
    toggle: (image: PreviewImage) => {
      setInserting(false);
      setMoving(moving?.offset === image.offset ? null : image);
    },
    place: (offset: number) => {
      if (moving) move?.(moving, offset);
      cancel();
    },
    start,
    handlers: {
      onPointerDownCapture: () => { suppressClick.current = false; },
      onPointerMove: pointerMove,
      onPointerUp: finish,
      onLostPointerCapture: () => { if (drag.current) cancel(); },
      onPointerCancel: cancel,
      onClickCapture: (event: React.MouseEvent) => {
        if (!suppressClick.current || event.detail === 0) return;
        suppressClick.current = false;
        event.preventDefault();
        event.stopPropagation();
      },
    },
  };
}
