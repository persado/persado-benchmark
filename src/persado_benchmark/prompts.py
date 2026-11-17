"""The prompt used to put a general-purpose LLM through the same blind test.

One prompt, two ways to use it:

* `--baseline gpt=llm:<model>` calls an OpenAI-compatible API, one test per call.
* `persado-benchmark prompt <file>` writes paste-ready prompts for any chat
  assistant; save the replies and pass them back with `--baseline gpt=reply:<file>`.

The prompt is deliberately fair to the LLM: it gets the same content a
marketer would see, the channel and industry, a clear target (relative response
within one test) and a strict output format. It gets no results and no hints.
Change it with --llm-prompt if you think a better one exists - that is a fair
way to try to prove the benchmark wrong.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Dict, List

from .data import BlindExperiment

OUTCOME = {"click": "click-through rate", "open": "open rate",
           "conversion": "conversion rate"}

SYSTEM = ("You are an expert direct-response marketer. You predict which marketing "
          "message will get the best response from its audience.")

# Placeholders: {context} {outcome} {tests} {format}
TEMPLATE = """\
Below are marketing messages from past A/B tests{context}. Within each test, the \
messages went to comparable random splits of the same audience at the same time, so \
differences in response come from the wording.

For every message, predict its {outcome} relative to the other messages in the same \
test. Give each message a score from 0 to 100, where a higher score means a higher \
{outcome}. Scores are only compared within a test, never across tests.

Rules
- Judge only the text shown. You have not been given results; do not ask for them or \
search for them.
- Consider what drives response on this channel: clarity of the offer, relevance, \
emotional appeal, urgency, specificity, length and tone.
- Score every message. Keep the messages in the order given.
- Reply with JSON only. No explanation, no markdown.

{format}

{tests}"""

FORMAT_SINGLE = ('Reply format: {"scores": [s1, s2, ...]} with exactly {n} numbers, one per '
                 'message, in the order given.')
FORMAT_BATCH = ('Reply format: one line per test, {"test": "<test id>", "scores": [s1, s2, ...]}, '
                'with one number per message in the order given. Copy each test id exactly.')


def test_key(exp: BlindExperiment) -> str:
    """Short, order-independent id for a test, safe for an LLM to copy back."""
    return "T" + hashlib.sha1(exp.id.encode()).hexdigest()[:6]


def _context(exps: List[BlindExperiment]) -> str:
    channels = {e.channel for e in exps if e.channel}
    industries = {e.industry for e in exps if e.industry}
    bits = []
    if len(channels) == 1:
        bits.append(f"channel: {channels.pop()}")
    if len(industries) == 1:
        bits.append(f"industry: {industries.pop()}")
    return f" ({', '.join(bits)})" if bits else ""


def _messages(exp: BlindExperiment) -> str:
    lines = []
    for i, v in enumerate(exp.variants, 1):
        if len(v.fields) == 1:
            lines.append(f"{i}. {v.text}")
        else:
            lines.append(f"{i}. " + " | ".join(f"{k}: {t}" for k, t in v.fields))
    return "\n".join(lines)


def _fill(template: str, **values) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def render_single(exp: BlindExperiment, metric: str, template: str = TEMPLATE) -> str:
    return _fill(template, context=_context([exp]), outcome=OUTCOME.get(metric, "response rate"),
                 format=_fill(FORMAT_SINGLE, n=len(exp.variants)),
                 tests="Messages:\n" + _messages(exp))


def render_batch(exps: List[BlindExperiment], metric: str, template: str = TEMPLATE) -> str:
    tests = "\n\n".join(f"Test {test_key(e)}\n{_messages(e)}" for e in exps)
    return SYSTEM + "\n\n" + _fill(
        template, context=_context(exps), outcome=OUTCOME.get(metric, "response rate"),
        format=FORMAT_BATCH, tests=tests) + "\n"


def parse_scores(text: str):
    """Scores from a single-test reply: {"scores": [...]}, tolerant of code fences."""
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    return data["scores"] if isinstance(data, dict) else data


def parse_batch_reply(text: str) -> Dict[str, List[float]]:
    """{test id: scores} from pasted replies; anything that is not a result line is ignored."""
    out: Dict[str, List[float]] = {}
    for m in re.finditer(r"\{[^{}]*\}", text):
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "test" in obj and isinstance(obj.get("scores"), list):
            out[str(obj["test"]).strip()] = obj["scores"]
    return out
