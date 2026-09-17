import { useEffect, useState } from "react";

import type { AdminClient } from "../lib/types";

type Props = {
  client: AdminClient;
  messageId: string;
};

export function OrderPhoto({ client, messageId }: Props) {
  const [url, setUrl] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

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

  if (missing) {
    return (
      <div className="mt-2 rounded-lg border border-dashed border-[var(--line-strong)] px-3 py-4 text-xs text-[var(--text-muted)]">
        Todavía no disponible
      </div>
    );
  }
  if (!url) {
    return <div className="mt-2 h-32 animate-pulse rounded-lg bg-[var(--bg-hover)]" />;
  }
  return (
    <img
      src={url}
      alt="Foto de la orden"
      loading="lazy"
      decoding="async"
      className="mt-2 max-h-72 w-full rounded-lg border border-[var(--line)] object-cover object-top"
    />
  );
}
