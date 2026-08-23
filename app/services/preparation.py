"""How the patient has to come to the laboratory, for the order they sent.

An order mixes studies, and their preparations do not simply concatenate: a
hemogram needs no fasting and a lipid panel needs twelve hours, so listing both
gives the patient two instructions and lets them follow the wrong one. Fasting
is therefore a number in the sheet, and the strictest one wins here — decided
by code, not read out of prose.

Everything that is not fasting (no alcohol, first morning urine, come before
10am) does concatenate, so those sentences are quoted verbatim from the sheet
and de-duplicated.

Nothing here talks to the network. The caller resolves the studies; this only
turns them into the sentence the patient reads.
"""

from app.providers.knowledge import StudyEntry


def preparation_note(entries: list[StudyEntry]) -> str | None:
    """The preparation line for a whole order, or None when there is nothing
    trustworthy to say.

    None is returned for an empty list, which is how the caller signals that
    not every practice resolved. Partial preparation is worse than silence: it
    reads as complete, and the study it omits may be the one that needed the
    longest fast.
    """
    if not entries:
        return None

    lines: list[str] = []
    hours = [e.fasting_hours for e in entries if e.fasting_hours is not None]
    if hours:
        longest = max(hours)
        if longest > 0:
            lines.append(f"Tenés que venir con *{longest} horas de ayuno*.")
        else:
            lines.append("No necesitás ayuno.")

    # Two studies can carry the same instruction at different strengths — "sin
    # alcohol 24 hs" and "sin alcohol 72 hs". Printing both is the fasting
    # problem again on a smaller scale, so sentences are grouped by their text
    # with the numbers taken out, and the largest number in each group wins.
    strongest: dict[str, tuple[int, str]] = {}
    order: list[str] = []
    for entry in entries:
        for sentence in _sentences(entry.preanalytic_requirements):
            key = _family(sentence)
            magnitude = _magnitude(sentence)
            if key not in strongest:
                order.append(key)
                strongest[key] = (magnitude, sentence)
            elif magnitude > strongest[key][0]:
                strongest[key] = (magnitude, sentence)
    lines.extend(_drop_subsumed([strongest[key][1] for key in order]))

    if not lines:
        return None
    return "Para estos estudios:\n" + "\n".join(f"• {line}" for line in lines)


def _drop_subsumed(sentences: list[str]) -> list[str]:
    """Remove any instruction another one already contains.

    Two studies can word the same requirement at different lengths — "primera
    orina de la mañana en frasco estéril" and the same phrase plus "comprado en
    farmacia". Both are true, but printing both reads as two separate steps.
    The longer one carries the shorter, so the shorter goes.
    """
    kept: list[str] = []
    for sentence in sentences:
        needle = sentence.lower().rstrip(".")
        if any(needle in other.lower() and other != sentence for other in sentences):
            continue
        kept.append(sentence)
    return kept


def _family(sentence: str) -> str:
    """The sentence with its digits removed — what makes two variants the same
    instruction ("sin alcohol 24 hs antes" / "sin alcohol 72 hs antes")."""
    return "".join(c for c in sentence.lower() if not c.isdigit()).strip()


def _magnitude(sentence: str) -> int:
    """The largest number in the sentence: how strong that variant is."""
    numbers, current = [], ""
    for char in sentence:
        if char.isdigit():
            current += char
        elif current:
            numbers.append(int(current))
            current = ""
    if current:
        numbers.append(int(current))
    return max(numbers) if numbers else 0


def _sentences(text: str) -> list[str]:
    """Split a requirements cell into sentences, keeping their punctuation.

    The sheet holds one or more full sentences per study; splitting lets two
    studies that share one instruction ("Podés tomar agua.") state it once.
    """
    parts = [part.strip() for part in text.replace("\n", " ").split(".")]
    return [f"{part}." for part in parts if part]
