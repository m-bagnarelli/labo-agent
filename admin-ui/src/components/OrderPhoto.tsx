import { useEffect, useState } from "react";

import type { AdminClient } from "../lib/types";
import {
  Attachment,
  AttachmentContent,
  AttachmentDescription,
  AttachmentMedia,
  AttachmentTitle,
  AttachmentTrigger,
} from "@/components/ui/attachment";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Spinner } from "@/components/ui/spinner";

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
      <Attachment className="mt-2" state="error" orientation="vertical">
        <AttachmentMedia variant="icon" />
        <AttachmentContent>
          <AttachmentTitle>Foto de la orden</AttachmentTitle>
          <AttachmentDescription>Todavía no disponible</AttachmentDescription>
        </AttachmentContent>
      </Attachment>
    );
  }

  if (!url) {
    return (
      <Attachment className="mt-2" state="processing" orientation="vertical">
        <AttachmentMedia variant="icon">
          <Spinner />
        </AttachmentMedia>
        <AttachmentContent>
          <AttachmentTitle>Foto de la orden</AttachmentTitle>
          <AttachmentDescription>Cargando…</AttachmentDescription>
        </AttachmentContent>
      </Attachment>
    );
  }

  return (
    <Attachment className="mt-2" state="done" orientation="vertical">
      <AttachmentMedia variant="image">
        <img src={url} alt="" loading="lazy" decoding="async" />
      </AttachmentMedia>
      <AttachmentContent>
        <AttachmentTitle>Foto de la orden</AttachmentTitle>
        <AttachmentDescription>Tocá para agrandar</AttachmentDescription>
      </AttachmentContent>
      <Dialog>
        <DialogTrigger asChild>
          <AttachmentTrigger aria-label="Ver la foto de la orden más grande" />
        </DialogTrigger>
        <DialogContent
          aria-describedby={undefined}
          className="max-w-[min(96vw,72rem)] sm:max-w-[min(96vw,72rem)]"
        >
          <DialogTitle className="sr-only">Foto de la orden</DialogTitle>
          <img
            src={url}
            alt="Foto de la orden"
            className="max-h-[92vh] w-auto max-w-full justify-self-center object-contain"
          />
        </DialogContent>
      </Dialog>
    </Attachment>
  );
}
