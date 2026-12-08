"""Prompt formats and teacher-forced span extraction (copied verbatim from the pilot code base).

Standard library only. This file is copied verbatim to the confidential VM next to
``vm_scorer.py``, so it must not import anything outside the standard library and must stay
compatible with Python 3.10.

Three formats are supported.  A format turns a (query, label) pair into one prompt string plus
``span_start``: the character offset at which the *scored span* begins.  The score of a candidate
is the sum of the token log-probabilities of that span, read back from vLLM's echoed prompt
log-probabilities (``echo=True, max_tokens=0``).

``direct``        "Query: {x}\\nIntent: {label}"   scores the label tokens          (CCI-style)
``channel``       "Intent: {label}\\nQuery: {x}"   scores the query tokens          (noisy channel)
``channel_desc``  "This message is about {label}.\\nMessage: {x}"  scores the query tokens

For the channel formats every candidate scores the *same* token sequence (the query) under a
different conditioning label, so the softmax over candidates is a Bayes posterior under a uniform
label prior and no length normalisation is needed.
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple

BOS = "<bos>"
FORMATS = ("direct", "channel", "channel_desc")
SCORES_QUERY = {"direct": False, "channel": True, "channel_desc": True}


def build_prompt(fmt: str, query: str, label: str) -> Tuple[str, int]:
    """Return ``(prompt, span_start)``; ``prompt[span_start:]`` is the scored span."""
    if fmt == "direct":
        head = f"Query: {query}\nIntent:"
        return head + " " + label, len(head)
    if fmt == "channel":
        head = f"Intent: {label}\nQuery:"
        return head + " " + query, len(head)
    if fmt == "channel_desc":
        head = f"This message is about {label}.\nMessage:"
        return head + " " + query, len(head)
    raise ValueError(f"unknown format {fmt!r}; expected one of {FORMATS}")


def span_logprob(
    tokens: Sequence[str],
    token_logprobs: Sequence[Optional[float]],
    prompt: str,
    span_start: int,
) -> Tuple[float, int]:
    """Sum of token log-probs over the scored span, and the number of tokens in it.

    Alignment is done by concatenating the returned token strings (after the leading BOS) and
    requiring that this reproduces ``prompt`` exactly, so a wrong offset convention cannot
    silently shift the span.  Raises ``ValueError`` on any inconsistency.
    """
    toks = list(tokens)
    lps = list(token_logprobs)
    if len(toks) != len(lps):
        raise ValueError("tokens and token_logprobs differ in length")
    if toks and toks[0] == BOS:
        toks, lps = toks[1:], lps[1:]
    if "".join(toks) != prompt:
        raise ValueError("token strings do not reproduce the prompt")
    pos = 0
    start_idx = None
    for i, t in enumerate(toks):
        if pos == span_start:
            start_idx = i
            break
        if pos > span_start:
            break
        pos += len(t)
    if start_idx is None:
        raise ValueError("no token boundary at the span start (tokenisation merges across it)")
    seg = lps[start_idx:]
    if not seg:
        raise ValueError("empty scored span")
    if any(v is None for v in seg):
        raise ValueError("missing log-prob inside the scored span")
    return float(sum(seg)), len(seg)
