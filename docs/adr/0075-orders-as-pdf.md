# ADR 0075 — Orders sent as a PDF are read like a photo

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Open gaps — «Orders as PDF»  
**Does not change:** the photo pipeline (ack → vision → read turn, ADR 0061), unreadable → another photo, two → a person, studies checked on read (ADR 0070)

## Context

Patients get digital prescriptions as PDFs and forward them by WhatsApp. They
arrive as `document` messages, which the engine answered with
`UNSUPPORTED_MEDIA`. The Claude API reads PDFs natively (a `document` content
block, scanned pages included), so no new dependency is needed.

## Decision

1. `parse_webhook` names attachments by their mime type, since the stored
   message keeps none: `application/pdf` → type `pdf`; a photo sent as a file
   (`image/jpeg|png|webp`) → `image`. Anything else stays `document`.
2. `ORDER_MESSAGE_TYPES = {image, pdf}` (`app/domain/order.py`) is what the
   engine treats as an order to read. A PDF goes through the same ack, vision
   job and read turn as a photo; the model sees «El paciente mandó la orden en
   PDF.».
3. Vision (`extract_order`) sends a PDF as a base64 `document` block, untouched
   (no downscale); images as before. The API rejects a corrupt, encrypted or
   oversized PDF with a 4xx: not retried, stored as unreadable, so the patient
   is asked for another (`PHOTO_RETAKE`).
4. The bucket keeps the original as `<wa_message_id>.pdf` with
   `application/pdf`; the panel shows «Orden en PDF» and opens it in a new
   tab (the message `type` tells the SPA which; `/admin/media` is unchanged).
5. Copy: the ack is «Recibí tu orden.» for both; `UNSUPPORTED_MEDIA` says
   orders are read «en foto o PDF»; the prompt's `order_photo` slot accepts the
   PDF. The slot and request kind keep their names (`order_photo`).

## Consequences

- No page count check (it would need a PDF library). The API caps a request at
  32 MB / 100 pages for the vision model; downloads are capped at 20 MB, so a
  bigger file fails the download and the turn runtime hands it to a person.
- A PDF with several orders reads the main one, like a photo with two.
- Golden `pdf_order_happy_path` checks routing only (vision is scripted);
  reading a real PDF is checked on staging.
