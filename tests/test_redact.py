"""Patient data out of telemetry (ADR 0092): the redactor and the Sentry hooks.

Pure functions: no database, no Langfuse or Sentry client.
"""

import sentry_sdk

from app.domain.order import ExtractedPractice, OrderExtraction
from app.observability import forward_errors_to_sentry, scrub_sentry_event
from app.redact import REDACTED, redact, redact_text

CONVERSATION = "3f2a1b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b"


def test_dni_and_phone_are_masked():
    assert redact_text("mi dni es 30111222") == "mi dni es [num]"
    assert redact_text("mi dni es 30.111.222") == "mi dni es [num]"
    assert redact_text("llamame al +54 9 11 2233-4455") == "llamame al [tel]"
    assert redact_text("5491122334455") == "[tel]"


def test_uuids_and_words_stay_readable():
    text = f"conversación {CONVERSATION}: hemograma y glucemia, OSDE"
    assert redact_text(text) == text


def test_vision_output_identity_fields_are_redacted():
    extraction = OrderExtraction(
        is_medical_order=True,
        patient_full_name="PEREZ, JUAN",
        document_type="DNI",
        document_number="30111222",
        birth_date="01/02/1980",
        insurer_name="OSDE",
        credential_number="61 234567 8",
        doctor_name="GOMEZ, ANA",
        practices=[ExtractedPractice(name="Hemograma", abbreviation="HEMO")],
    )
    masked = redact(extraction.model_dump())
    for field in (
        "patient_full_name",
        "document_number",
        "birth_date",
        "credential_number",
        "doctor_name",
    ):
        assert masked[field] == REDACTED
    assert masked["document_type"] == "DNI"
    assert masked["insurer_name"] == "OSDE"
    assert masked["practices"] == [{"name": "Hemograma", "abbreviation": "HEMO"}]
    # Absent stays absent: the trace still shows what was read.
    assert redact({"patient_full_name": None})["patient_full_name"] is None


def test_unparsed_vision_text_is_redacted():
    raw = '{"patient_full_name": "PEREZ, JUAN", "insurer_name": "OSDE", "doctor_name": "GOM'
    masked = redact_text(raw)
    assert "PEREZ" not in masked and "GOM" not in masked
    assert '"insurer_name": "OSDE"' in masked
    assert '"patient_full_name": "[redacted]"' in masked


def test_dict_repr_in_an_error_is_redacted():
    error = "can't adapt {'patient_full_name': 'PEREZ, JUAN', 'insurer_name': 'OSDE'}"
    masked = redact_text(error)
    assert "PEREZ" not in masked
    assert "'patient_full_name': '[redacted]'" in masked
    assert "'insurer_name': 'OSDE'" in masked


def test_desk_turn_input_is_redacted():
    data = {
        "system": "Sos el mostrador.",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "mi dni es 30111222"}]},
        ],
    }
    masked = redact(data)
    assert masked["messages"][0]["content"][0]["text"] == "mi dni es [num]"
    assert masked["system"] == "Sos el mostrador."


def test_sentry_event_is_scrubbed():
    event = {
        "event_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
        "request": {
            "url": "https://api.example/webhook/whatsapp",
            "data": {"entry": [{"text": "mi dni es 30111222"}]},
            "cookies": {"session": "x"},
        },
        "exception": {
            "values": [
                {
                    "type": "WhatsAppError",
                    "value": "rejected 400: recipient 5491122334455",
                    "stacktrace": {"frames": [{"function": "send", "vars": {"to": "549..."}}]},
                }
            ]
        },
        "breadcrumbs": {"values": [{"message": "dni 30111222", "data": {"to": "5491122334455"}}]},
        "extra": {"conversation_id": CONVERSATION, "error": "dni 30.111.222"},
    }
    scrubbed = scrub_sentry_event(event, {})
    assert "data" not in scrubbed["request"] and "cookies" not in scrubbed["request"]
    value = scrubbed["exception"]["values"][0]
    assert value["value"] == "rejected [num]: recipient [tel]"
    assert "vars" not in value["stacktrace"]["frames"][0]
    assert scrubbed["breadcrumbs"]["values"][0] == {"message": "dni [num]", "data": {"to": "[tel]"}}
    assert scrubbed["extra"] == {"conversation_id": CONVERSATION, "error": "dni [num]"}
    assert scrubbed["event_id"] == "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def test_error_logs_reach_sentry(monkeypatch):
    sent = []
    monkeypatch.setattr(
        sentry_sdk, "capture_exception", lambda error, **kw: sent.append(("exc", error, kw))
    )
    monkeypatch.setattr(
        sentry_sdk, "capture_message", lambda message, **kw: sent.append(("msg", message, kw))
    )

    forward_errors_to_sentry(None, "info", {"event": "outbox.item_done", "level": "info"})
    assert sent == []

    forward_errors_to_sentry(
        None, "error", {"event": "outbox.dead_letter", "level": "error", "outbox_id": 7}
    )
    kind, message, kw = sent.pop()
    assert (kind, message) == ("msg", "outbox.dead_letter")
    assert kw["extras"] == {"outbox_id": 7} and kw["level"] == "error"

    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        error = exc
        forward_errors_to_sentry(
            None, "exception", {"event": "desk.tool_failed", "level": "error", "exc_info": True}
        )
    kind, captured, kw = sent.pop()
    assert kind == "exc" and captured is error
    assert kw["tags"] == {"log_event": "desk.tool_failed"}
