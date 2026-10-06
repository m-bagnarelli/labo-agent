"""Medical order domain: lifecycle status and raw extraction models.

The order's own lifecycle is independent of the conversation FSM
(docs/database.md). `OrderExtraction` is the *raw* vision output: values as
written on the order, no interpretation. Matching/validation against the
coverage sheet and LabWin happens later in gates (`validated_data`), never
here — the LLM proposes, the code disposes.
"""

from enum import StrEnum

from pydantic import BaseModel, Field

# Inbound message types that carry an order to read (the webhook names a PDF
# attachment `pdf` and a photo sent as a file `image`).
ORDER_MESSAGE_TYPES = frozenset({"image", "pdf"})


class OrderStatus(StrEnum):
    EXTRACTED = "extracted"
    VALIDATED = "validated"
    CONFIRMED = "confirmed"
    LOADED = "loaded"
    FAILED = "failed"


class ExtractedPractice(BaseModel):
    """One practice line, exactly as written on the order."""

    name: str = Field(
        description="Nombre de un estudio pedido, como figura en la orden. "
        "No unir dos estudios ni dos abreviaturas en un name."
    )
    abbreviation: str | None = Field(
        default=None,
        description="Abreviatura o código de este mismo estudio si figura en la orden "
        "(ej. GLU, HEMO); null si no figura. Otro estudio escrito al lado va como entrada aparte.",
    )


class OrderExtraction(BaseModel):
    """Structured content read from an order photo. Field descriptions reach
    the model through the output schema, complementing the extraction prompt.

    Everything is verbatim: the model transcribes, it does not normalize,
    complete or guess. Unreadable fields go in `illegible_fields`, absent
    fields stay null.
    """

    is_medical_order: bool = Field(
        description="true si la imagen es una orden médica/pedido de análisis; "
        "false si es cualquier otra cosa (foto personal, captura, documento ajeno)."
    )
    patient_full_name: str | None = Field(
        default=None, description="Apellido y nombre del paciente tal como figuran."
    )
    document_type: str | None = Field(
        default=None, description="Tipo de documento tal como figura (DNI, LC, LE, pasaporte)."
    )
    document_number: str | None = Field(
        default=None, description="Número de documento tal como figura, sin puntos ni espacios."
    )
    birth_date: str | None = Field(default=None, description="Fecha de nacimiento tal como figura.")
    insurer_name: str | None = Field(
        default=None,
        description="Obra social o prepaga tal como figura (nombre, sigla o ambas).",
    )
    credential_number: str | None = Field(
        default=None, description="Número de credencial/afiliado tal como figura."
    )
    doctor_name: str | None = Field(default=None, description="Médico solicitante tal como figura.")
    order_date: str | None = Field(default=None, description="Fecha de la orden tal como figura.")
    practices: list[ExtractedPractice] = Field(
        default_factory=list,
        description="Prácticas leídas con certeza, una por renglón impreso. "
        "No unir dos renglones ni dos abreviaturas en un name. "
        "No incluir un renglón dudoso: va en unread_practice_count.",
    )
    unread_practice_count: int = Field(
        default=0,
        ge=0,  # parse-time only; Anthropic rejects `minimum` (see _sanitize_schema)
        description="Renglones de práctica que se ven en la orden pero no se "
        "leen con certeza (viñeta sin texto, tachadura, TSH vs T3). No adivinar. "
        "Cero si todos los renglones se leyeron o no hay renglones.",
    )
    illegible_fields: list[str] = Field(
        default_factory=list,
        description="Campos presentes pero ilegibles (ej. 'credential_number'). "
        "No incluir campos ausentes. Los renglones de práctica no leídos van "
        "en unread_practice_count, no acá.",
    )
