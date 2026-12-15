import { useRef, useState } from 'react';
import { X, ZoomIn, ZoomOut } from 'lucide-react';

interface ZoomImageProps {
  src: string;
  alt: string;
  className: string;
  thumbnail?: string;
  onLoad?: () => void;
  onError?: () => void;
}

export function ZoomImage({ src, thumbnail, alt, className, onLoad, onError }: ZoomImageProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [zoomed, setZoomed] = useState(false);
  const [fallback, setFallback] = useState(false);
  const [fullFailed, setFullFailed] = useState(false);
  const preview = thumbnail && !fallback ? thumbnail : src;

  function show() {
    setOpen(true);
    setZoomed(false);
    setFullFailed(false);
    dialog.current?.showModal();
  }

  return <>
    <button type="button" className="group relative block w-full cursor-zoom-in"
      aria-label={'放大查看 ' + alt} onClick={show}>
      <img className={className} src={preview} loading="lazy" decoding="async"
        referrerPolicy="no-referrer" alt={alt} onLoad={onLoad}
        onError={() => preview !== src ? setFallback(true) : onError?.()} />
      <ZoomIn aria-hidden className="absolute bottom-1 right-1 size-6 rounded-full bg-black/60 p-1 text-white opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" />
    </button>
    <dialog ref={dialog} aria-label="图片大图预览"
      className="m-auto h-dvh max-h-none w-screen max-w-none bg-transparent p-0 text-white backdrop:bg-black/85"
      onClose={() => setOpen(false)}
      onKeyDown={event => { if (event.key === 'Escape') event.stopPropagation(); }}
      onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
      {open && <>
        <div className="absolute right-4 top-4 z-10 flex gap-2">
          <button type="button" className="rounded-full bg-stone-800/90 p-2.5 hover:bg-teal-800"
            aria-label={zoomed ? '适应窗口' : '继续放大'} onClick={() => setZoomed(!zoomed)}>
            {zoomed ? <ZoomOut size={20} /> : <ZoomIn size={20} />}
          </button>
          <button type="button" className="rounded-full bg-stone-800/90 p-2.5 hover:bg-teal-800"
            aria-label="关闭大图" onClick={() => dialog.current?.close()}><X size={20} /></button>
        </div>
        <div className="flex h-full overflow-auto overscroll-contain px-3 py-16"
          onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
          <img src={fullFailed ? preview : src} alt={alt} referrerPolicy="no-referrer"
            onError={() => setFullFailed(true)}
            onClick={() => setZoomed(!zoomed)}
            className={zoomed ? 'm-auto w-[175vw] max-w-none shrink-0 cursor-zoom-out self-center' :
              'm-auto h-auto max-h-full w-auto max-w-full cursor-zoom-in object-contain'} />
        </div>
        <p className="pointer-events-none absolute inset-x-0 bottom-2 mx-auto line-clamp-2 max-w-3xl px-4 text-center text-sm leading-5">
          {fullFailed ? '原图暂时无法加载' : alt}
        </p>
      </>}
    </dialog>
  </>;
}
