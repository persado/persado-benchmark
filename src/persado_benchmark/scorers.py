"""Scorers: anything that turns the variants of one experiment into scores.

A scorer receives a ``BlindExperiment`` (content only) and returns one number
per variant, higher = predicted to perform better. Scores are only compared
within an experiment, so scale does not matter.

Specs accepted on the command line:

    persado                     Persado prediction API (PERSADO_API_KEY, PERSADO_API_URL)
    column:<header>             scores already sitting in a column of your file
    py:<module-or-file>:<func>  your model: func(texts, context) -> list of scores
    cmd:<shell command>         any language: JSON on stdin, JSON list of scores on stdout
    llm:<model>                 any OpenAI-compatible chat endpoint (LLM_API_KEY, LLM_BASE_URL)
    llm:<provider>:<model>      a named provider with its own key: openai (OPENAI_API_KEY),
                                anthropic (ANTHROPIC_API_KEY)
    reply:<file>                replies pasted back from a chat assistant (see `prompt`)
    workbook[:<model>]          scores in a model-evaluation workbook that came back
                                scored: Persado's runs, or the named model's
    length | random             trivial baselines
"""
from __future__ import annotations

import hashlib
import http.client
import importlib
import importlib.util
import json
import os
import random
import re
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Dict, List, Optional

from . import prompts
from .data import BlindExperiment, Dataset, norm, run_column


class ScorerError(Exception):
    pass


class QuotaExhausted(ScorerError):
    """Every further call will fail the same way, so the run stops instead of
    working through the remaining experiments one refusal at a time."""


def _error_code(body: str) -> Optional[str]:
    try:
        return (json.loads(body).get("error") or {}).get("code")
    except (ValueError, AttributeError):
        return None


class Scorer:
    name = "scorer"
    repeat = False      # worth scoring several times to measure run-to-run stability
    cacheable = False   # network / expensive: cache responses on disk

    def score(self, exp: BlindExperiment, run: int = 0) -> List[float]:
        raise NotImplementedError

    def identity(self) -> str:
        return self.name

    def scored_as(self, experiments) -> Optional[list]:
        """The context this scorer sends with the copy, if any, for the lock."""
        return None


def _check(scores, exp: BlindExperiment, who: str) -> List[float]:
    if isinstance(scores, dict):
        scores = scores.get("scores")
    if not isinstance(scores, (list, tuple)) or len(scores) != len(exp.variants):
        raise ScorerError(f"{who}: expected {len(exp.variants)} scores for experiment "
                          f"{exp.id}, got {scores!r}")
    try:
        return [float(s) for s in scores]
    except (TypeError, ValueError):
        raise ScorerError(f"{who}: non-numeric score in {scores!r}")


# ----------------------------------------------------------------------- Persado

#: Touchpoint keys the API accepts, per channel.
#: Source: Persado Martech API, "Channels and touchpoints".
CHANNEL_TOUCHPOINTS = {
    "EMAIL_SUBJECT": ("text", "subject_line"),
    "EMAIL_SUBJECT_BODY": ("subject_line", "preheader", "headline", "subheadline", "body", "cta"),
    "SMS_EMS": ("text",),
    "PUSH_NOTIFICATION": ("headline", "body"),
    "IN_APP_BODY": ("header", "subheadline", "body", "cta"),
    "WEB_PAGE": ("preheadline", "headline", "subheadline", "body", "cta"),
    "WEB_BANNER": ("preheadline", "headline", "subheadline", "body", "cta"),
    "ADWORD": ("headline", "description"),
    "FACEBOOK_AD": ("text", "headline", "link_description"),
    "LINKEDIN_AD": ("text", "headline", "link_description"),
    "DIRECT_MAIL": ("envelope_front", "envelope_back", "letter_preheadline", "letter_headline",
                    "letter_subheadline", "letter_body", "letter_cta", "letter_closing"),
}

#: POST /v1/performance predicts 1 to 10 variants per call. Larger tests are split
#: across calls, which is sound because each variant is predicted on its own,
#: with the model its touchpoints select. See docs/api-contract.md.
MAX_VARIANTS_PER_CALL = 10

#: Spellings seen in exports, mapped to the API's channel enum.
CHANNEL_ALIASES = {
    "EMAIL_SUBJECT_LINE": "EMAIL_SUBJECT", "SUBJECT_LINE": "EMAIL_SUBJECT",
    "EMAIL": "EMAIL_SUBJECT", "SMS": "SMS_EMS", "PUSH": "PUSH_NOTIFICATION",
    "GOOGLE_AD": "ADWORD", "SEARCH_AD": "ADWORD", "DISPLAY": "WEB_BANNER",
}

#: Internal field name -> the channel keys it may be sent as, best first.
_FIELD_ALIASES = {
    "text": ("text", "subject_line", "headline", "letter_headline", "envelope_front"),
    "preheader": ("preheader", "letter_preheadline", "preheadline"),
    "headline": ("headline", "letter_headline", "subject_line"),
    "body": ("body", "letter_body", "description", "link_description"),
    "cta": ("cta", "letter_cta"),
}

DEFAULT_PERSADO_BASE = "https://api.persado.com/api"
PERFORMANCE_PATH = "/v1/performance"


def _enum(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", str(value).strip().upper()).strip("_")


def _api_base(url: str) -> str:
    """The API root from either a base URL or any endpoint URL under it.

    PERSADO_API_URL is the base, but a full endpoint URL is easy to paste from
    the reference; only its base is used, so the request always goes to
    /v1/performance.
    """
    return re.sub(r"/v1/[a-z]+$", "", url.split("?")[0].rstrip("/"))


def round_half_up(value: float) -> float:
    """Nearest integer, halves away from zero: 64.5 -> 65, 64.49 -> 64.

    /v1/performance answers with two decimals; the model-evaluation workbook is
    filled with whole-number scores. Rounding here keeps ties in the scores -
    which decide what the workbook counts as a tie - the same as the workbook
    would see them. Decimal, so 64.5 sent as JSON is rounded as the 64.5 it was
    written as.
    """
    return float(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _retry_after(headers, attempt: int, cap: float) -> float:
    """Seconds to wait: what the server asked for, else exponential backoff."""
    asked = headers.get("Retry-After")
    if asked is not None:
        try:                      # an explicit 0 means "now", and is honoured as one
            return min(max(float(asked), 0.0), cap)
        except (TypeError, ValueError):
            pass                  # an HTTP-date, which we do not parse: back off instead
    return min(2 ** attempt, cap)


class _Throttle:
    """A pause every request honours.

    One 429 holds all the workers back, not just the one that hit it: with
    several threads in flight, a limit the server states once is otherwise
    rediscovered by each of them in turn, and the run burns its retries in
    parallel instead of waiting out the window.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._until = 0.0
        self.responses = 0          # rate_limited answers since the last reset
        self.paused = 0.0           # wall-clock seconds the run was held back

    def wait(self) -> None:
        while True:
            with self._lock:
                left = self._until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 5.0))

    def hold(self, seconds: float) -> None:
        """Hold every worker for ``seconds``, and count it.

        Workers that hit the limit together extend one shared window, so only
        the part of a hold beyond the window already running is added: the
        total is time the run actually lost, not that time once per worker.
        """
        with self._lock:
            now = time.monotonic()
            until = max(self._until, now + seconds)
            self.paused += until - max(self._until, now)
            self._until = until
            self.responses += 1

    def clear(self) -> None:
        with self._lock:
            self._until = 0.0

    def reset(self) -> None:
        """Start a run's count from zero."""
        with self._lock:
            self._until, self.responses, self.paused = 0.0, 0, 0.0

    def stats(self) -> dict:
        with self._lock:
            return {"responses": self.responses, "paused_seconds": round(self.paused, 1)}


#: Shared by every request this process makes to the scoring API.
RATE_LIMIT = _Throttle()

#: 429 is a queue, not a failure: a per-minute quota outlasts the few seconds
#: the other retryable codes deserve, so it gets its own, longer budget.
RATE_LIMIT_RETRIES = 8
RATE_LIMIT_BACKOFF_CAP = 60.0
RETRY_CODES = (500, 502, 503, 504)


def _send(url: str, body, headers: dict, timeout: float = 60,
          retries: int = 5) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req_headers = {"Accept": "application/json", "User-Agent": "persado-benchmark"}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    req_headers.update(headers)
    attempt = limited = 0
    while True:
        RATE_LIMIT.wait()
        try:
            req = urllib.request.Request(url, data=data, headers=req_headers,
                                         method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                raw = e.read().decode(errors="replace")
            finally:
                e.close()
            detail = raw[:300]
            if e.code == 429 and _error_code(raw) == "quota_exhausted":
                # The key's lifetime run budget is spent. Unlike rate_limited
                # there is no Retry-After, because no amount of waiting helps.
                # Whether anything was cached is the caller's to say: --no-cache
                # is decided in the CLI, not here.
                raise QuotaExhausted(
                    f"HTTP 429 quota_exhausted from {url}: the API key's run quota is "
                    f"used up, so waiting will not help.")
            if e.code == 429 and limited < RATE_LIMIT_RETRIES:
                RATE_LIMIT.hold(_retry_after(e.headers, limited, RATE_LIMIT_BACKOFF_CAP))
                limited += 1
                continue
            if e.code in RETRY_CODES and attempt < retries:
                time.sleep(_retry_after(e.headers, attempt, 30.0))
                attempt += 1
                continue
            hint = (" — the key's rate limit outlasted the retries; run it again "
                    "later, with a lower --concurrency if you raised it"
                    if e.code == 429 else "")
            raise ScorerError(f"HTTP {e.code} from {url}: {detail}{hint}")
        except urllib.error.URLError as e:
            # urllib raises URLError while connecting or sending: the server never
            # received a whole request, so nothing was scored or charged and
            # trying again is safe.
            if attempt < retries:
                time.sleep(min(2 ** attempt, 30))
                attempt += 1
                continue
            raise ScorerError(f"Could not reach {url}: {e}")
        except (OSError, http.client.HTTPException) as e:
            # Anything else - a timeout waiting for the answer, a dropped or
            # half-read response - happens after the request was sent. The
            # server may have scored it, and every call is charged, so a retry
            # could pay twice. Not retried; nothing is cached, so the test is
            # scored again only if the run is repeated.
            raise ScorerError(
                f"No complete answer from {url} ({type(e).__name__}: {e}). The request "
                f"was sent and may have been scored and charged, so it was not "
                f"retried; this test is reported as failed.")


def post_json(url: str, body: dict, headers: dict, timeout: float = 60,
              retries: int = 5) -> dict:
    return _send(url, body, headers, timeout, retries)


#: What a run sends when neither the file nor a flag names them. They are the
#: API's own defaults, sent explicitly so a run's record says what was used.
#: Language is sent only with the default country: for any other country the
#: API picks that country's language, which a fixed "en" would override.
DEFAULT_COUNTRY, DEFAULT_LANGUAGE = "US", "en"


class PersadoScorer(Scorer):
    """Client for Persado's Martech API, POST /v1/performance.

    Wire format per the published reference (api.persado.com/api, OpenAPI at
    persado-api.json): bearer auth; the request carries ``channel``,
    ``account`` and 1-10 ``variants`` of touchpoint keys; the answer is
    synchronous, with ``results[i].performance``, a 0-100 prediction with two
    decimals, one result per variant. Unknown request fields are rejected with
    400, so nothing but copy, channel and account identity is sent.

    The two decimals are rounded half up to an integer, the form the
    model-evaluation workbook uses (see ``round_half_up``).
    """
    name = "Persado"
    repeat = True
    cacheable = True

    def __init__(self, api_key: Optional[str] = None, url: Optional[str] = None,
                 channel: Optional[str] = None, industry: Optional[str] = None,
                 account: Optional[str] = None, country: Optional[str] = None,
                 language: Optional[str] = None, timeout: float = 60):
        self.api_key = api_key or os.environ.get("PERSADO_API_KEY")
        base = url or os.environ.get("PERSADO_API_URL") or DEFAULT_PERSADO_BASE
        self.url = _api_base(base) + PERFORMANCE_PATH
        self.account = account
        self.country, self.language = country, language
        for var, flag in (("PERSADO_COUNTRY", "--country"), ("PERSADO_LANGUAGE", "--language")):
            # Read until 0.7.0. Ignoring a value someone set would change their
            # scores without a word, so the run stops and says what replaced it.
            if os.environ.get(var):
                raise ScorerError(
                    f"{var} is no longer read. Pass {flag} {os.environ[var]} (or give "
                    f"the file a {flag[2:]} column) and unset {var}.")
        self.channel, self.industry = channel, industry
        self.timeout = timeout
        if not self.api_key:
            raise ScorerError("The Persado scorer needs PERSADO_API_KEY.")

    # -- identity ---------------------------------------------------------
    def identity(self) -> str:
        # The endpoint and the rounding are part of what a cached score means:
        # change either and earlier cached values must not be read back.
        return (f"persado|{self.url}|round-half-up|{self.channel}|{self.industry}|"
                f"{self.country}|{self.language}")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    # -- request ----------------------------------------------------------
    def _channel(self, exp: BlindExperiment) -> str:
        raw = _enum(exp.channel or self.channel or "EMAIL_SUBJECT")
        ch = CHANNEL_ALIASES.get(raw, raw)
        if ch not in CHANNEL_TOUCHPOINTS:
            raise ScorerError(
                f"Persado: unknown channel {ch!r}. The API accepts: "
                + ", ".join(sorted(CHANNEL_TOUCHPOINTS)))
        return ch

    def _touchpoints(self, variant, channel: str) -> dict:
        allowed = CHANNEL_TOUCHPOINTS[channel]
        out: Dict[str, str] = {}
        for field, value in variant.fields:
            if not value:
                continue
            key = next((k for k in _FIELD_ALIASES.get(field, (field,)) if k in allowed), None)
            if key is None or key in out:
                raise ScorerError(
                    f"Persado: field {field!r} has no touchpoint on channel {channel}. "
                    f"That channel accepts: {', '.join(allowed)}.")
            out[key] = value
        if not out:
            raise ScorerError(f"Persado: no text to send for channel {channel}.")
        return out

    def build_request(self, exp: BlindExperiment, variants=None) -> dict:
        channel = self._channel(exp)
        variants = exp.variants if variants is None else variants
        return {"channel": channel, "account": self._account(exp),
                "variants": [self._touchpoints(v, channel) for v in variants]}

    def _account(self, exp: BlindExperiment) -> dict:
        name = exp.account or self.account
        if not name:
            raise ScorerError(
                "Persado needs a brand name: pass --account, or give the file an account "
                "column (also read as brand, client, advertiser). The API refuses a "
                "request without account.name.")
        account = {"name": name}
        industry = exp.industry or self.industry
        if industry:
            account["industry"] = _enum(industry)
        account["country"] = (exp.country or self.country or DEFAULT_COUNTRY).strip().upper()
        language = exp.language or self.language
        if not language and account["country"] == DEFAULT_COUNTRY:
            language = DEFAULT_LANGUAGE
        if language:
            account["language"] = language.strip().lower()
        return account

    def scored_as(self, experiments) -> list:
        """Each brand, channel, industry, country and language the requests
        carried, with how many tests carried it, exactly as sent: after the
        flags filled blanks, the defaults applied, and names were turned into
        the API's values. A language left to the API (a country other than the
        default, with none given) is recorded as null.

        Industry changes Persado's score, and a brand Persado works with may
        too, so a score means little without them. A test whose request could
        not be built is left out: it was never sent.
        """
        combos: Dict[tuple, int] = {}
        for exp in experiments:
            try:
                account = self._account(exp)
                key = (account["name"], self._channel(exp), account.get("industry"),
                       account.get("country"), account.get("language"))
            except ScorerError:
                continue
            combos[key] = combos.get(key, 0) + 1
        out = []
        for (brand, channel, industry, country, language), n in combos.items():
            out.append({"brand": brand, "channel": channel, "industry": industry,
                        "country": country, "language": language, "tests": n})
        return out

    # -- response ---------------------------------------------------------
    def parse_response(self, resp: dict, variants) -> List[float]:
        """Rounded scores, in the order the variants were sent.

        A result has no index, and the reference says only "one result per
        variant", so results are read by position. Each one echoes its text,
        though: where a variant is a single touchpoint that echo can be
        checked, and a result carrying another variant's text means the order
        did not hold - which is raised rather than scored against the wrong copy.
        """
        if not isinstance(resp, dict):
            raise ScorerError(f"Persado: expected a JSON object, got {type(resp).__name__}.")
        items = resp.get("results")
        n = len(variants)
        if not isinstance(items, list) or len(items) != n:
            raise ScorerError(f"Persado: expected {n} results, got {json.dumps(resp)[:300]}")
        sent = [v.fields[0][1] if len(v.fields) == 1 else None for v in variants]
        out: List[float] = []
        for i, item in enumerate(items):
            echoed = item.get("text") if isinstance(item, dict) else None
            if sent[i] is not None and echoed != sent[i] and echoed in sent:
                raise ScorerError(f"Persado: result {i} carries the text of another "
                                  f"variant ({echoed!r}); results came back out of order.")
            perf = item.get("performance") if isinstance(item, dict) else None
            if perf is None:
                raise ScorerError(f"Persado: no performance score for variant {i} "
                                  f"({str(echoed)[:80]!r}). A missing score is not a zero.")
            out.append(round_half_up(perf))
        return out

    # -- one experiment ---------------------------------------------------
    def score(self, exp: BlindExperiment, run: int = 0) -> List[float]:
        scores: List[float] = []
        for i in range(0, len(exp.variants), MAX_VARIANTS_PER_CALL):
            chunk = exp.variants[i:i + MAX_VARIANTS_PER_CALL]
            resp = post_json(self.url, self.build_request(exp, chunk), self._headers(),
                             self.timeout)
            scores.extend(self.parse_response(resp, chunk))
        return scores


# --------------------------------------------------------------------- baselines

class RandomScorer(Scorer):
    name = "random"
    repeat = True

    def __init__(self, seed: int = 0):
        self.seed = seed

    def score(self, exp, run=0):
        rng = random.Random(f"{self.seed}|{exp.id}|{run}")
        return [rng.random() for _ in exp.variants]


class LengthScorer(Scorer):
    """Shorter is better. A sanity floor: a useful model should beat this."""
    name = "shortest-wins"

    def score(self, exp, run=0):
        return [-float(len(v.text)) for v in exp.variants]


class ColumnScorer(Scorer):
    """Scores that already exist in the data file (e.g. your model's logged score)."""

    def __init__(self, dataset: Dataset, column: str, name: str):
        self.name = name
        self.headers = {norm(h): h for row in list(dataset.rows.values())[:1] for h in row}
        self.column = column if column in self.headers.values() else self.headers.get(norm(column))
        # wide files keep one score column per variant: model_score_a, model_score_b
        self.per_variant = self.column is None and any(
            h.startswith(norm(column)) for h in self.headers)
        if self.column is None and not self.per_variant:
            raise ScorerError(f"column:{column} - no such column in the data file.")
        self.requested = column
        self.rows = dataset.rows

    def score(self, exp, run=0):
        out = []
        for v in exp.variants:
            col = self.column or self.headers.get(norm(self.requested) + norm(v.id))
            raw = str(self.rows[(exp.id, v.id)].get(col, "")).replace(",", "").strip()
            try:
                out.append(float(raw.rstrip("%")))
            except ValueError:
                raise ScorerError(f"{self.name}: no numeric '{self.requested}' for a variant "
                                  f"of experiment {exp.id}")
        return out


def _context(exp: BlindExperiment) -> dict:
    return {"experiment_id": exp.id, "channel": exp.channel, "industry": exp.industry,
            "account": exp.account, "country": exp.country, "language": exp.language,
            "variants": [{"id": v.id, "text": v.text, "fields": v.as_dict()}
                         for v in exp.variants]}


class CallableScorer(Scorer):
    """py:package.module:function or py:path/to/file.py:function.

    The function is called as ``function(texts, context)`` and returns one score
    per text. ``context`` carries experiment_id, channel, industry, account,
    country, language and variants.
    """
    repeat = True

    def __init__(self, target: str, name: str):
        self.name = name
        mod, _, func = target.rpartition(":")
        if not mod:
            raise ScorerError(f"py:{target} - use py:<module-or-file>:<function>")
        if mod.endswith(".py") or os.sep in mod:
            spec = importlib.util.spec_from_file_location(Path(mod).stem, mod)
            if spec is None or spec.loader is None:
                raise ScorerError(f"Cannot import {mod}")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        else:
            module = importlib.import_module(mod)
        self.fn = getattr(module, func)

    def score(self, exp, run=0):
        return _check(self.fn([v.text for v in exp.variants], _context(exp)), exp, self.name)


class CommandScorer(Scorer):
    """cmd:<command> - JSON context on stdin, JSON list of scores on stdout."""
    repeat = True

    def __init__(self, command: str, name: str):
        self.name, self.command = name, shlex.split(command)

    def score(self, exp, run=0):
        proc = subprocess.run(self.command, input=json.dumps(_context(exp)),
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise ScorerError(f"{self.name}: command failed: {proc.stderr.strip()[:300]}")
        try:
            return _check(json.loads(proc.stdout), exp, self.name)
        except json.JSONDecodeError:
            raise ScorerError(f"{self.name}: stdout was not JSON: {proc.stdout[:200]!r}")


#: Providers an llm: spec can name, each with its own endpoint and key, so one
#: run can put models from several providers side by side. Each speaks the
#: OpenAI chat-completions format, so one client serves them all. The third
#: entry is the variable that moves the endpoint: OPENAI_BASE_URL, as the
#: OpenAI SDK reads it, so a key issued by a gateway that speaks OpenAI's
#: format goes to that gateway. ANTHROPIC_BASE_URL is not read: it names
#: Anthropic's own API, not the OpenAI-format endpoint used here.
#: What ``--baseline default`` runs: the two LLMs the model-evaluation
#: workbook compares Persado with, named as its Opus and Astra blocks are, so
#: their runs land in those blocks. Any other LLM is named the usual way,
#: NAME=llm:<provider>:<model>, and takes the next free block.
DEFAULT_BASELINES = [
    ("Opus 5.5", "llm:anthropic:claude-opus-5-5"),
    ("Astra 6.2", "llm:openai:gpt-6-2-astra"),
]

LLM_PROVIDERS = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
    "anthropic": ("https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", None),
}


class LLMScorer(Scorer):
    """llm:[<provider>:]<model> - a general-purpose LLM as a baseline, via an
    OpenAI-compatible API.

    Without a provider, the endpoint and key come from LLM_BASE_URL and
    LLM_API_KEY, which one run can set only once. A provider from
    ``LLM_PROVIDERS`` brings its own endpoint and key instead.

    Uses the published prompt in prompts.py (or --llm-prompt), one test per call.

    temperature (--llm-temperature) is sent only when given: some models refuse
    the parameter outright (Claude Opus 5.5 answers that it is deprecated), so
    by default each model samples as its provider decides.
    """
    repeat = True
    cacheable = True

    def __init__(self, model: str, name: str, metric: str = "click",
                 template: Optional[str] = None, provider: Optional[str] = None,
                 temperature: Optional[float] = None):
        self.name, self.model, self.metric = name, model, metric
        self.temperature = temperature
        self.template = template or prompts.TEMPLATE
        if provider:
            base, key_var, base_var = LLM_PROVIDERS[provider]
            self.base = ((base_var and os.environ.get(base_var)) or base).rstrip("/")
            self.key = os.environ.get(key_var)
            if not self.key:
                raise ScorerError(f"llm:{provider}:{model} needs {key_var}.")
            return
        self.base = (os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not self.key:
            raise ScorerError("llm: scorer needs LLM_API_KEY (and LLM_BASE_URL for "
                              "non-OpenAI endpoints), or a provider: llm:anthropic:<model> "
                              "or llm:openai:<model>. No API key? Use `persado-benchmark "
                              "prompt` and paste the prompt into any chat assistant.")

    def identity(self):
        digest = hashlib.sha1((prompts.SYSTEM + self.template).encode()).hexdigest()
        # A temperature changes the replies, so cached ones from a run without
        # it (or with another) must not stand in for them.
        t = "" if self.temperature is None else f"|t={self.temperature:g}"
        return f"llm|{self.base}|{self.model}|{self.metric}|{digest}{t}"

    def score(self, exp, run=0):
        body = {"model": self.model,
                "messages": [{"role": "system", "content": prompts.SYSTEM},
                             {"role": "user",
                              "content": prompts.render_single(exp, self.metric, self.template)}]}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        data = post_json(f"{self.base}/chat/completions", body,
                         {"Authorization": f"Bearer {self.key}"})
        content = data["choices"][0]["message"]["content"]
        try:
            return _check(prompts.parse_scores(content), exp, self.name)
        except (json.JSONDecodeError, KeyError, TypeError):
            raise ScorerError(f"{self.name}: reply was not the requested JSON: {content[:200]!r}")


class ReplyScorer(Scorer):
    """reply:<file> - scores pasted back from a chat assistant.

    The file holds the assistant's replies to the prompts written by
    `persado-benchmark prompt`. Several files (comma separated) count as repeat runs.
    """
    repeat = True

    def __init__(self, files: str, name: str):
        self.name = name
        self.runs = []
        for f in files.split(","):
            path = Path(f.strip())
            if not path.exists():
                raise ScorerError(f"reply:{f} - file not found.")
            self.runs.append(prompts.parse_batch_reply(path.read_text(encoding="utf-8")))
        if not any(self.runs):
            raise ScorerError(f"reply:{files} - found no lines like "
                              '{"test": "T1a2b3c", "scores": [..]}.')

    def score(self, exp, run=0):
        replies = self.runs[min(run, len(self.runs) - 1)]
        key = prompts.test_key(exp)
        if key not in replies:
            raise ScorerError(f"{self.name}: no reply for test {key} ({exp.id})")
        return _check(replies[key], exp, self.name)


class WorkbookScorer(Scorer):
    """workbook[:<model>] - scores already in a model-evaluation workbook's run columns.

    ``workbook`` reads the first model's "Run 1".."Run 5" (Persado's, in the
    workbook); ``workbook:Opus 5.5`` reads "Opus 5.5 Run 1".."Opus 5.5 Run 5".
    A CSV with those headers reads the same way.

    A blank cell is passed on as a blank, not filled in: the workbook skips a
    run that left a message unscored, and a scorer that copied Run 1 into it
    would weigh Run 1 twice and count a run that never happened as agreeing.
    """
    name = "Persado"
    repeat = True

    def __init__(self, dataset: Dataset, model: Optional[str] = None):
        self.rows = dataset.rows
        first = workbook_models(dataset, scored_only=False)
        if not first:
            raise ScorerError("workbook: the file has no 'Run 1' column. This scorer reads "
                              "a model-evaluation workbook that came back scored.")
        self.first = first[0]
        self.model = (model or self.first).strip()
        if self.model not in first:
            raise ScorerError(f"workbook:{self.model}: no '{self.model} Run 1' column. "
                              f"Models in this file: {', '.join(first)}.")
        self.name = self.model

    def score(self, exp, run=0):
        col = run_column(self.model, self.first, run + 1)
        out = []
        for v in exp.variants:
            value = self.rows[(exp.id, v.id)].get(col)
            if value is None or (isinstance(value, str) and not value.strip()):
                out.append(None)
                continue
            try:
                out.append(float(value))
            except (TypeError, ValueError):
                raise ScorerError(f"workbook: '{value}' in {col} of '{exp.id}' is not a score")
        return out


def workbook_models(dataset: Dataset, scored_only: bool = True) -> List[str]:
    """The models whose run columns a file carries, in order: the first is the
    one in plain "Run 1".."Run 5" (Persado, unless the workbook names it
    otherwise), then each "<name> Run 1". With ``scored_only``, only those
    with at least one score."""
    rows = list(dataset.rows.values())
    if not rows:
        return []
    headers = list(rows[0])
    named = rows[0].get("__models") or ["Persado"]
    models = ([named[0]] if "Run 1" in headers else []) + [
        m.group(1) for h in headers
        for m in [re.match(r"^(.*\S) Run 1$", str(h))] if m and h != "Run 1"]
    if not models or not scored_only:
        return models

    def scored(model):
        cols = [run_column(model, models[0], i) for i in range(1, 6)]
        return any(r.get(c) not in (None, "") for r in rows for c in cols)
    return [m for m in models if scored(m)]


# ------------------------------------------------------------------------ caching

class Cached(Scorer):
    """Disk cache so an interrupted or repeated benchmark never pays twice."""

    def __init__(self, inner: Scorer, directory):
        self.inner, self.name, self.repeat = inner, inner.name, inner.repeat
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def identity(self):
        return self.inner.identity()

    def scored_as(self, experiments):
        return self.inner.scored_as(experiments)

    def score(self, exp, run=0):
        parts = [self.inner.identity(), exp.channel, exp.industry, exp.account, run,
                 [v.fields for v in exp.variants]]
        # Country and language join the key only when given. A test without
        # them is sent the API's defaults, which score exactly as sending
        # nothing did (checked live), so scores cached before they were sent
        # stay valid and are not paid for again.
        if exp.country or exp.language:
            parts.append([exp.country, exp.language])
        key = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
        f = self.dir / f"{key}.json"
        if f.exists():
            return json.loads(f.read_text())
        scores = self.inner.score(exp, run)
        f.write_text(json.dumps(scores))
        return scores


def build(spec: str, dataset: Dataset, name: Optional[str] = None,
          channel: Optional[str] = None, industry: Optional[str] = None,
          account: Optional[str] = None, cache_dir=None, seed: int = 0,
          llm_prompt: Optional[str] = None, country: Optional[str] = None,
          language: Optional[str] = None, llm_temperature: Optional[float] = None) -> Scorer:
    kind, _, arg = spec.partition(":")
    kind = kind.strip().lower()
    if kind == "persado":
        s: Scorer = PersadoScorer(channel=channel, industry=industry, account=account,
                                  country=country, language=language)
    elif kind == "random":
        s = RandomScorer(seed)
    elif kind in ("length", "shortest-wins"):
        s = LengthScorer()
    elif kind == "column" and arg:
        s = ColumnScorer(dataset, arg, name or arg)
    elif kind == "py" and arg:
        s = CallableScorer(arg, name or arg.rpartition(":")[2])
    elif kind == "cmd" and arg:
        s = CommandScorer(arg, name or "command")
    elif kind == "llm" and arg:
        # A known provider before a colon names it; any other colon belongs to
        # the model's own name, as in llama3:8b on a local endpoint.
        provider, sep, model = arg.partition(":")
        if sep and model and provider.strip().lower() in LLM_PROVIDERS:
            s = LLMScorer(model, name or model, dataset.metric, llm_prompt,
                          provider=provider.strip().lower(), temperature=llm_temperature)
        else:
            s = LLMScorer(arg, name or arg, dataset.metric, llm_prompt,
                          temperature=llm_temperature)
    elif kind == "reply" and arg:
        s = ReplyScorer(arg, name or "LLM")
    elif kind == "workbook":
        s = WorkbookScorer(dataset, arg or None)
    else:
        raise ScorerError(f"Unknown scorer spec '{spec}'. See `persado-benchmark run --help`.")
    if name:
        s.name = name
    if cache_dir and s.cacheable:
        s = Cached(s, cache_dir)
    return s
