"""Literal allele classification shared with explorer/indelPav.js (50 bp boundary)."""

import re


def classify_allele(ref: str, alt: str) -> str | None:
    """Return SNP/InDel/PAV for an uppercase, prefix-anchored literal ALT."""
    if not re.fullmatch('[ACGT]+', ref) or not re.fullmatch('[ACGT]+', alt) or ref == alt:
        return None
    change = len(alt) - len(ref)
    if not change:
        return 'SNP' if len(ref) == 1 else None
    if not (alt.startswith(ref) or ref.startswith(alt)):
        return None
    return 'PAV' if abs(change) >= 50 else 'InDel'
