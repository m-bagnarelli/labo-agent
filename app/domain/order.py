"""Medical order domain: lifecycle status and raw extraction models.

The order's own lifecycle is independent of the conversation FSM
(docs/database.md). `OrderExtraction` is the *raw* vision output: values as
written on the order, no interpretation. Matching/validation against the
coverage sheet and LabWin happens later in gates (`validated_data`), never
here — the LLM proposes, the code disposes.
"""

from enum import StrEnum

from pydantic import BaseModel, Field


class OrderStatus(StrEnum):
    EXTRACTED = "extracted"
    VALIDATED = "validated"
    CONFIRMED = "confirmed"
    LOADED = "loaded"
    FAILED = "failed"


class ExtractedPractice(BaseModel):
    """One practice line, exactly as written on the order."""

    name: str = Field(description="Nombre de la práctica tal como figura en la orden.")
    abbreviation: str | None = Field(
        default=None,
        description="Abreviatura o código si figura en la orden (ej. GLU, HEMO); null si no figura.",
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
    birth_date: str | None = Field(
        default=None, description="Fecha de nacimiento tal como figura."
    )
    insurer_name: str | None = Field(
        default=None,
        description="Obra social o prepaga tal como figura (nombre, sigla o ambas).",
    )
    credential_number: str | None = Field(
        default=None, description="Número de credencial/afiliado tal como figura."
    )
    doctor_name: str | None = Field(
        default=None, description="Médico solicitante tal como figura."
    )
    order_date: str | None = Field(
        default=None, description="Fecha de la orden tal como figura."
    )
    practices: list[ExtractedPractice] = Field(
        default_factory=list, description="Prácticas solicitadas, una por renglón de la orden."
    )
    illegible_fields: list[str] = Field(
        default_factory=list,
        description="Campos presentes pero ilegibles (ej. 'credential_number'). "
        "No incluir campos ausentes.",
    )
