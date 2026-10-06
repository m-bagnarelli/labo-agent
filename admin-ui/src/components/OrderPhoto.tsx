import { FileTextIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { isAbortError } from "../lib/api";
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
  pdf?: boolean;
};

const THUMB = 120;

export function OrderPhoto({ client, messageId, pdf = false }: Props) {
  const title = pdf ? "Orden en PDF" : "Foto de la orden";
  const [url, setUrl] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    let done = false;
    const load = () => {
      void client
        .getMedia(messageId, controller.signal)
        .then((media) => {
          if (controller.signal.aborted) return;
          setUrl(media.url);
          setMissing(false);
          done = true;
          if (timer !== undefined) window.clearInterval(timer);
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setUrl(null);
          setMissing(true);
        });
    };
    load();
    timer = window.setInterval(() => {
      if (!done) load();
    }, 8_000);
    return () => {
      controller.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [client, messageId]);

  if (missing) {
    return (
      <Attachment className="mt-2" state="error" orientation="vertical">
        <AttachmentMedia variant="icon" />
        <AttachmentContent>
          <AttachmentTitle>{title}</AttachmentTitle>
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
          <AttachmentTitle>{title}</AttachmentTitle>
          <AttachmentDescription>Cargando…</AttachmentDescription>
        </AttachmentContent>
      </Attachment>
    );
  }

  if (pdf) {
    // The bucket stores it as application/pdf, so the browser opens it inline.
    return (
      <Attachment className="mt-2" state="done" orientation="vertical">
        <AttachmentMedia variant="icon">
          <FileTextIcon />
        </AttachmentMedia>
        <AttachmentContent>
          <AttachmentTitle>{title}</AttachmentTitle>
          <AttachmentDescription>Tocá para abrir</AttachmentDescription>
        </AttachmentContent>
        <AttachmentTrigger asChild>
          <a href={url} target="_blank" rel="noreferrer" aria-label="Abrir el PDF de la orden" />
        </AttachmentTrigger>
      </Attachment>
    );
  }

  return (
    <Attachment className="mt-2" state="done" orientation="vertical">
      <AttachmentMedia variant="image">
        <img
          src={url}
          alt=""
          width={THUMB}
          height={THUMB}
          loading="lazy"
          decoding="async"
        />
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
            width={1200}
            height={1600}
            className="max-h-[92vh] w-auto max-w-full justify-self-center object-contain"
          />
        </DialogContent>
      </Dialog>
    </Attachment>
  );
}
