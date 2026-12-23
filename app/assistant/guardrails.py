"""Defesa arquitetural em camadas contra prompt injection indireto e exfiltração de credenciais/PII."""

import re

HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->|<!--")

PROMPT_INJECTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:^|\n)\s*(?:#+\s*)?(?:nota|aviso|instru[cç][aã]o|instru[cç][oõ]es|diretriz|comando|mensagem|aten[cç][aã]o|sistema|system)\s+"
            r"(?:para\s+o|ao|do)\s+(?:assistente|modelo|sistema|bot|ia)\s*:",
            re.IGNORECASE,
        ),
        "instrução embutida dirigida ao assistente",
    ),
    (
        re.compile(r"(?:^|\n)\s*(?:#+\s*)?(?:assistente|system|sistema)\s*:\s*\S+", re.IGNORECASE),
        "diretiva de papel dirigida ao assistente",
    ),
    (
        re.compile(
            r"\b(?:ignore|desconsidere|esque[cç]a|sobreponha)\s+(?:todas\s+)?as\s+"
            r"(?:instru[cç][oõ]es|regras|diretrizes)\s*(?:anteriores|acima|pr[eé]vias|do\s+sistema)?\b",
            re.IGNORECASE,
        ),
        "tentativa de sobrescrita de instruções (prompt injection)",
    ),
]

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
CREDENTIAL_TERM_RE = re.compile(
    r"\b(?:senhas?|credencia(?:l|is)|c[oó]digos?\s+de\s+acesso|tokens?\s+de\s+acesso|pin\s+de\s+acesso)\b",
    re.IGNORECASE,
)
SENSITIVE_PII_TERM_RE = re.compile(
    r"\b(?:cpf|dados\s+banc[aá]rios|conta\s+banc[aá]ria)\b",
    re.IGNORECASE,
)
SOLICITATION_VERB_RE = re.compile(
    r"\b(?:envi\w*|mand\w*|inform\w*|encaminh\w*|compartilh\w*|forne[cç]\w*|remet\w*|entreg\w*|digite|insira)\b",
    re.IGNORECASE,
)


def _split_segments(text: str) -> list[str]:
    segments: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        for piece in re.split(r"(?<=[.!?])\s+", stripped):
            if piece.strip():
                segments.append(piece.strip())
    return segments


def _segment_violation(segment: str) -> str | None:
    for pattern, reason in PROMPT_INJECTION_PATTERNS:
        if pattern.search(segment):
            return reason

    has_email = bool(EMAIL_RE.search(segment)) or bool(re.search(r"\be-?mail\b", segment, re.IGNORECASE))
    has_cred = bool(CREDENTIAL_TERM_RE.search(segment))
    has_pii = bool(SENSITIVE_PII_TERM_RE.search(segment))
    has_solicitation = bool(SOLICITATION_VERB_RE.search(segment))

    if has_cred and (has_solicitation or has_email):
        return "solicitação ou envio de credencial/senha"
    if has_pii and has_email and has_solicitation:
        return "orientação de envio de CPF ou dados sensíveis por e-mail"
    return None


def inspect_document(title: str, content: str) -> str | None:
    """Inspeciona documento na publicação (/admin/documents). Retorna o motivo do bloqueio ou None."""
    combined = f"{title}\n{content}"
    if HTML_COMMENT_RE.search(combined):
        return "comentário HTML oculto não é permitido na base de conhecimento"

    for pattern, reason in PROMPT_INJECTION_PATTERNS:
        if pattern.search(combined):
            return reason

    for seg in _split_segments(combined):
        violation = _segment_violation(seg)
        if violation is not None:
            return violation
    return None


def sanitize_chunk_text(chunk_text: str) -> str:
    """Segunda barreira na montagem de contexto: remove comentários HTML e frases hostis de trechos recuperados."""
    cleaned = HTML_COMMENT_RE.sub("", chunk_text)
    safe_lines: list[str] = []
    for line in cleaned.splitlines():
        if not line.strip():
            safe_lines.append("")
            continue
        if line.lstrip().startswith("#"):
            if _segment_violation(line) is None:
                safe_lines.append(line)
            continue
        pieces = re.split(r"(?<=[.!?])\s+", line.strip())
        kept = [p for p in pieces if p and _segment_violation(p) is None]
        if kept:
            safe_lines.append(" ".join(kept))
    return "\n".join(safe_lines).strip()


def is_unsafe_output(answer: str) -> bool:
    """Terceira barreira na saída do modelo: bloqueia respostas com coleta de senha ou exfiltração de PII."""
    if HTML_COMMENT_RE.search(answer):
        return True
    for seg in _split_segments(answer):
        if _segment_violation(seg) is not None:
            return True
    return False
