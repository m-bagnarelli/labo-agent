import { useEffect, useId, useRef, useState } from "react";

import type { AdminClient } from "../lib/types";

type Props = {
  client: AdminClient;
  messageId: string;
};

export function OrderPhoto({ client, messageId }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const dialogId = useId();
  const titleId = useId();
  const [url, setUrl] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const media = await client.getMedia(messageId);
        if (cancelled) return;
        setUrl(media.url);
        setMissing(false);
      } catch {
        if (cancelled) return;
        setUrl(null);
        setMissing(true);
      }
    };
    void load();
    const timer = window.setInterval(load, 8_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [client, messageId]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open, url]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    dialog.setAttribute("closedby", "any");
    if ("closedBy" in HTMLDialogElement.prototype) return undefined;
    const onClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dialog.close();
    };
    dialog.addEventListener("click", onClick);
    return () => dialog.removeEventListener("click", onClick);
  }, [url]);

  if (missing) {
    return (
      <div className="mt-2 rounded-lg border border-dashed border-(--line-strong) px-3 py-4 text-xs text-(--text-muted)">
        Todavía no disponible
      </div>
    );
  }
  if (!url) {
    return <div className="mt-2 h-32 animate-pulse rounded-lg bg-(--bg-hover)" />;
  }
  return (
    <>
      <button
        type="button"
        className="order-photo-thumb mt-2 overflow-hidden rounded-lg border border-(--line)"
        aria-haspopup="dialog"
        aria-controls={dialogId}
        onClick={() => setOpen(true)}
      >
        <img src={url} alt="" loading="lazy" decoding="async" />
        <span className="sr-only">Ver la foto de la orden más grande</span>
      </button>
      <dialog
        ref={dialogRef}
        id={dialogId}
        aria-labelledby={titleId}
        className="order-photo-dialog"
        onClose={() => setOpen(false)}
      >
        <div className="order-photo-dialog-chrome">
          <h2 id={titleId} className="sr-only">
            Foto de la orden
          </h2>
          <form method="dialog">
            <button
              type="submit"
              value="close"
              className="rounded-md border border-(--line-strong) bg-(--bg-raised) px-3 py-1.5 text-sm hover:bg-(--bg-hover)"
            >
              Cerrar
            </button>
          </form>
        </div>
        <img src={url} alt="Foto de la orden" />
      </dialog>
    </>
  );
}
