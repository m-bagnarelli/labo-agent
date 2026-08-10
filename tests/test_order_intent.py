"""detect_order_intent cases: order announcements vs. ordinary small talk.
Deterministic detection is what decides the invitation to upload a photo —
a false positive hijacks a legitimate question, so the negatives matter as
much as the positives."""

import pytest

from app.services.order_intent import detect_order_intent


@pytest.mark.parametrize(
    "text",
    [
        "Hola tengo una orden para hacerme unos análisis",
        "tengo una orden",
        "tengo la orden de mi médico",
        "me dieron una orden para sacarme sangre",
        "me dieron la orden",
        "quiero hacerme unos análisis",
        "necesito hacerme estudios",
        "para hacerme análisis de sangre",
        "quiero sacarme análisis",
        "tengo que hacerme análisis",
        "hola quiero hacerme un análisis de rutina",
        "quiero cargar la orden",
        "te mando la orden",
        "tengo un pedido médico para hacer análisis",
    ],
)
def test_announces_order_intent(text):
    assert detect_order_intent(text)


@pytest.mark.parametrize(
    "text",
    [
        "¿hacen análisis de orina?",
        "¿cuánto cuesta un análisis?",
        "¿atienden el sábado?",
        "¿para qué sirve el análisis de laboratorio?",
        "quiero saber los horarios",
        "quiero saber si toman PAMI",
        "buenos días",
        "gracias, chau",
        "",
    ],
)
def test_does_not_announce_order_intent(text):
    assert not detect_order_intent(text)
