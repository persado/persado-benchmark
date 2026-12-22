"""Turn A/B-test history exported from an ESP / CRM into blind experiments.

The loader produces two things and keeps them apart:

* ``BlindExperiment`` objects - content only. This is all a scorer ever sees.
* ``outcomes`` - observed results per variant, keyed by experiment and variant id.

Exports differ per platform, so columns are found by alias. Each source preset
only adds aliases for one platform's export; the default reads a plain
campaign / message / clicks / delivered table from any tool, and anything can
be overridden with ``--map field=Column``.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class DataError(Exception):
    pass


def norm(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header).lower())


# --------------------------------------------------------------------------- model

@dataclass(frozen=True)
class Variant:
    id: str
    fields: Tuple[Tuple[str, str], ...]  # (("text", "..."), ("preheader", "..."))

    @property
    def text(self) -> str:
        return "\n".join(v for _, v in self.fields)

    def as_dict(self) -> Dict[str, str]:
        return dict(self.fields)


@dataclass(frozen=True)
class BlindExperiment:
    """What a scorer receives. There is deliberately no outcome attribute."""
    id: str
    variants: Tuple[Variant, ...]
    channel: Optional[str] = None
    industry: Optional[str] = None
    account: Optional[str] = None   # brand name, sent to Persado as account.name
    country: Optional[str] = None   # where the copy ran; Persado defaults to US
    language: Optional[str] = None  # the copy's language; Persado's default follows country


@dataclass(frozen=True)
class Outcome:
    rate: float
    successes: Optional[float] = None
    trials: Optional[float] = None


@dataclass
class Dataset:
    experiments: List[BlindExperiment]
    outcomes: Dict[str, Dict[str, Outcome]]
    mapping: Dict[str, str]
    source: str
    metric: str
    layout: str
    rows_read: int
    groups_seen: int
    set_aside: Counter = field(default_factory=Counter)
    rows: Dict[Tuple[str, str], dict] = field(default_factory=dict)  # raw row per variant
    # Where each scored message sits in the file, so a scored copy can be written
    # back: (row location, wide-layout suffix or None) -> (experiment id, variant id).
    # A row location is the record's index, or its sheet row in a spreadsheet.
    placement: Dict[Tuple[object, Optional[str]], Tuple[str, str]] = field(default_factory=dict)
    locations: List[object] = field(default_factory=list)  # every row read, in order
    wide: Optional[Dict[str, Dict[str, str]]] = None       # suffix -> {kind: header}
    path: Optional[Path] = None
    sheet: Optional[str] = None

    @property
    def accounts(self) -> List[str]:
        """Distinct brands across the run, in first-seen order."""
        seen = []
        for e in self.experiments:
            if e.account and e.account not in seen:
                seen.append(e.account)
        return seen

    @property
    def n_variants(self) -> int:
        return sum(len(e.variants) for e in self.experiments)


def content_hash(experiments: List[BlindExperiment]) -> str:
    h = hashlib.sha256()
    for e in sorted(experiments, key=lambda e: e.id):
        h.update(json.dumps([e.id, [[v.id, v.fields] for v in e.variants]],
                            ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()


def outcomes_hash(outcomes: Dict[str, Dict[str, Outcome]]) -> str:
    canon = {e: {v: [o.rate, o.successes, o.trials] for v, o in sorted(vs.items())}
             for e, vs in sorted(outcomes.items())}
    return hashlib.sha256(json.dumps(canon, sort_keys=True).encode()).hexdigest()


# ------------------------------------------------------------------------- aliases

METRICS = {
    # metric -> (label, successes aliases, rate aliases)
    "click": ("click rate",
              ["unique_clicks", "unique_click", "clicks_unique", "unique_email_clicks",
               "clicked", "clicks", "total_clicks", "responses", "successes"],
              ["click_rate", "unique_click_rate", "ctr", "click_through_rate",
               "response_rate", "rate"]),
    "open": ("open rate",
             ["unique_opens", "unique_open", "opens_unique", "unique_email_opens",
              "opened", "opens", "total_opens", "responses", "successes"],
             ["open_rate", "unique_open_rate", "response_rate", "rate"]),
    "conversion": ("conversion rate",
                   ["conversions", "unique_conversions", "orders", "purchases",
                    "unique_placed_order", "placed_order", "total_purchases",
                    "responses", "successes"],
                   ["conversion_rate", "cvr", "placed_order_rate", "purchase_rate",
                    "response_rate", "rate"]),
}

BASE_ALIASES = {
    "experiment": ["experiment_id", "experiment", "ab_test_id", "ab_test", "ab_test_name",
                   "test_id", "test_name", "test", "campaign_id", "campaign_name", "campaign"],
    "variant": ["variant_id", "variant", "variant_name", "variation_id", "variation",
                "variation_name", "version", "message_id", "creative_id"],
    "text": ["text", "creative", "content", "copy", "message", "marketing_message",
             "subject_line", "subject", "email_subject"],
    "preheader": ["preheader", "preview_text", "preview"],
    "headline": ["headline"],
    "body": ["body", "body_text", "message_body"],
    "cta": ["cta", "call_to_action", "button_text"],
    "delivered": ["delivered", "delivered_impressions", "impressions", "deliveries",
                  "total_delivered", "messages_delivered",
                  "successful_deliveries", "number_delivered", "trials"],
    "sent": ["sent", "sends", "total_sent", "recipients", "total_recipients", "emails_sent",
             "send_count", "number_sent", "audience_size"],
    "channel": ["channel", "message_type", "medium"],
    "account": ["account", "account_name", "brand", "brand_name", "client",
                "advertiser", "company"],
    "industry": ["industry", "vertical"],
    "country": ["country", "market"],
    "language": ["language", "lang"],
}

# Presets add aliases in front of the generic ones. They are starting points built
# from each platform's commonly exported column names, not a guarantee: exports
# vary by account and report type. `persado-benchmark inspect` shows what matched.
SOURCES = {
    "generic": {"label": "Any tool", "aliases": {}, "export": (
        "The default. One row per message: campaign, message, unique clicks, delivered. "
        "`persado-benchmark template` writes a blank file. Persado's model-evaluation "
        "workbook (.xlsx) and wide files (creative_a, creative_b, response_rate_a, ...) "
        "are read as they are.")},
    "salesforce": {"label": "Salesforce Marketing Cloud", "export": (
        "Tracking > Sends export, or a query on the _Job / Send data views. "
        "One row per send (JobID). Add the A/B test or campaign name as the "
        "experiment column."),
        "aliases": {
            "experiment": ["ab_test_name", "test_name", "campaign_name", "campaign_id"],
            "variant": ["job_id", "send_id", "email_name", "email_id"],
            "text": ["email_subject", "subject"],
            "delivered": ["number_delivered", "delivered"],
            "sent": ["number_sent", "number_targeted", "send_count"],
        }},
    "klaviyo": {"label": "Klaviyo", "export": (
        "Analytics > Campaign performance export (CSV) with A/B variations "
        "included: one row per variation, grouped by campaign."),
        "aliases": {
            "experiment": ["campaign_id", "campaign_name"],
            "variant": ["variant_name", "variation_name", "variant_id", "message_id"],
            "text": ["subject", "subject_line"],
            "preheader": ["preview_text"],
            "delivered": ["successful_deliveries", "delivered"],
            "sent": ["total_recipients", "recipients"],
        }},
    "sailthru": {"label": "Sailthru (Marigold Engage)", "export": (
        "Campaign summary / blast stats export. A/B variants are separate rows; "
        "group them with the A/B test or campaign name column."),
        "aliases": {
            "experiment": ["ab_test_id", "ab_test", "test_name", "campaign_name", "name"],
            "variant": ["blast_id", "variant", "segment"],
            "text": ["subject", "subject_line"],
            "delivered": ["delivered", "email_count"],
            "sent": ["sent", "email_count", "count"],
            "successes_click": ["click_unique", "unique_clicks", "clicks"],
            "successes_open": ["open_unique", "unique_opens", "opens"],
            "successes_conversion": ["purch", "purchases", "purchase_count"],
        }},
    "braze": {"label": "Braze", "export": (
        "Campaign analytics CSV export with one row per variation.")
        , "aliases": {
            "experiment": ["campaign_id", "campaign_name", "campaign"],
            "variant": ["variation_name", "variant_name", "variation", "variation_api_id"],
            "text": ["subject", "title", "message", "body"],
            "delivered": ["deliveries", "unique_recipients"],
            "sent": ["sends", "sent"],
            "successes_conversion": ["primary_conversions", "conversions_a", "conversions"],
        }},
    "iterable": {"label": "Iterable", "export": (
        "Experiments / campaign metrics CSV export, one row per template variation.")
        , "aliases": {
            "experiment": ["experiment_id", "experiment_name", "campaign_id", "campaign_name"],
            "variant": ["template_id", "variation_id", "variation", "template_name"],
            "text": ["subject", "subject_line", "push_message", "sms_message"],
            "preheader": ["preheader_text"],
            "delivered": ["total_emails_delivered", "total_delivered", "delivered"],
            "sent": ["total_email_sends", "total_sends", "sends"],
            "successes_click": ["unique_email_clicks", "unique_clicks"],
            "successes_open": ["unique_email_opens_filtered", "unique_email_opens"],
            "successes_conversion": ["total_purchases", "unique_purchases", "conversions"],
        }},
}

FIELDS = ["experiment", "variant", "text", "preheader", "headline", "body", "cta",
          "successes", "delivered", "sent", "rate", "channel", "industry", "account",
          "country", "language"]
TOUCHPOINTS = ["text", "preheader", "headline", "body", "cta"]


def _aliases(source: str, metric: str) -> Dict[str, List[str]]:
    if source not in SOURCES:
        raise DataError(f"Unknown source '{source}'. Choose from: {', '.join(SOURCES)}")
    if metric not in METRICS:
        raise DataError(f"Unknown metric '{metric}'. Choose from: {', '.join(METRICS)}")
    extra = SOURCES[source]["aliases"]
    _, succ, rate = METRICS[metric]
    out = {}
    for f in FIELDS:
        if f == "successes":
            names = extra.get(f"successes_{metric}", []) + succ
        elif f == "rate":
            names = rate
        else:
            names = extra.get(f, []) + BASE_ALIASES[f]
        out[f] = list(OrderedDict.fromkeys(norm(n) for n in names))
    return out


def resolve_mapping(headers: List[str], source: str, metric: str,
                    overrides: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    overrides = overrides or {}
    by_norm = OrderedDict()
    for h in headers:
        by_norm.setdefault(norm(h), h)
    mapping, used = {}, set()
    for f, col in overrides.items():
        if f not in FIELDS:
            raise DataError(f"--map: unknown field '{f}'. Fields: {', '.join(FIELDS)}")
        real = col if col in headers else by_norm.get(norm(col))
        if real is None:
            raise DataError(f"--map {f}={col}: no such column. Columns: {', '.join(headers)}")
        mapping[f] = real
        used.add(real)
    aliases = _aliases(source, metric)
    for f in FIELDS:
        if f in mapping:
            continue
        for a in aliases[f]:
            h = by_norm.get(a)
            if h is not None and h not in used:
                mapping[f] = h
                used.add(h)
                break
    if "text" not in mapping and "variant" in mapping:
        mapping["text"] = mapping.pop("variant")  # e.g. columns: test_id, variant, clicks
    return mapping


# --------------------------------------------------------------------------- reading

def xlsx_sheet(wb, sheet: Optional[str], p: Path) -> str:
    """The sheet a workbook is read from: the one asked for, else the
    model-evaluation workbook's results sheet, else the first."""
    if sheet and sheet not in wb.sheetnames:
        raise DataError(f"No sheet '{sheet}' in {p.name}. Sheets: {', '.join(wb.sheetnames)}")
    if sheet:
        return sheet
    return "Score vs Response" if "Score vs Response" in wb.sheetnames else wb.sheetnames[0]


#: The model-evaluation workbook's layouts, newest first. The current one
#: carries three models side by side, each with five run columns; the one
#: before it carried Persado alone, in P..T. Both are still read: a client
#: may send back either.
WORKBOOK_LAYOUTS = [
    {"header": 14, "clicks": 6, "delivered": 7, "names": [3, 4, 5],
     "runs": [19, 31, 43], "messages_offset": -1},
    {"header": 13, "clicks": 4, "delivered": 5, "names": [3],
     "runs": [16], "messages_offset": 0},
]


def workbook_layout(ws) -> Optional[dict]:
    """The model-evaluation layout this sheet is in, with its models' names
    read off the score headers ("Opus 5.5 score" -> "Opus 5.5"); None for an
    ordinary table."""
    for lay in WORKBOOK_LAYOUTS:
        h = lay["header"]
        if (str(ws.cell(h, 1).value or "").strip() == "Campaign"
                and ws.cell(h, lay["runs"][0]).value == "Run 1"):
            names = []
            for c in lay["names"]:
                name = re.sub(r"\s*score$", "", str(ws.cell(h, c).value or "").strip(),
                              flags=re.I)
                # the first block is Persado's in every layout
                names.append(name or ("Persado" if not names else f"Model {len(names) + 1}"))
            return dict(lay, models=names)
    return None


def is_workbook(ws) -> bool:
    return workbook_layout(ws) is not None


def run_column(model: str, first: str, i: int) -> str:
    """The row key of a model's i-th run (1-based). The first model's runs are
    plain "Run 1".."Run 5", as they always were; the others carry their name:
    "Opus 5.5 Run 1". A CSV with the same headers reads the same way."""
    return f"Run {i}" if model == first else f"{model} Run {i}"


def _read_xlsx(p: Path, sheet: Optional[str]) -> List[dict]:
    """Read Persado's model-evaluation workbook, or any sheet with a header row."""
    try:
        import openpyxl
    except ImportError:
        raise DataError("Reading .xlsx needs openpyxl: pip install 'persado-benchmark[excel]' "
                        "(or save the sheet as CSV).")
    wb = openpyxl.load_workbook(p, data_only=True)
    ws = wb[xlsx_sheet(wb, sheet, p)]
    lay = workbook_layout(ws)
    if lay is None:  # an ordinary table: first row is the header
        it = ws.iter_rows(values_only=True)
        header = [str(h) if h is not None else f"col{i}" for i, h in enumerate(next(it, []))]
        return [dict(zip(header, r), __at=n) for n, r in enumerate(it, 2)
                if any(c is not None for c in r)]
    # Columns A/B are formulas pointing at "Enter messages" unless typed in
    # directly, and a file read without Excel has no values for formulas: read
    # the messages where they were typed. In the current layout "Enter
    # messages" starts a row higher than this sheet.
    src, offset = ws, 0
    if ws.title == "Score vs Response" and "Enter messages" in wb.sheetnames:
        src, offset = wb["Enter messages"], lay["messages_offset"]
    account, channel, industry = src["B1"].value, src["B2"].value, src["B3"].value
    first = lay["models"][0]
    rows = []
    for r in range(lay["header"] + 1, ws.max_row + 1):
        campaign, message = src.cell(r + offset, 1).value, src.cell(r + offset, 2).value
        if campaign is None or message is None:
            continue
        row = {"Campaign": campaign, "Marketing message": message,
               "Unique clicks": ws.cell(r, lay["clicks"]).value,
               "Delivered": ws.cell(r, lay["delivered"]).value,
               "__at": r, "__models": lay["models"]}
        for model, c0 in zip(lay["models"], lay["runs"]):
            for i in range(5):
                row[run_column(model, first, i + 1)] = ws.cell(r, c0 + i).value
        if account:
            row["Account"] = account
            row["__account_cell"] = f"{src.title}!B1"
        if channel:
            row["Channel"] = channel
        if industry:
            row["Industry"] = industry
        rows.append(row)
    return rows


def read_rows(path, sheet: Optional[str] = None) -> List[dict]:
    p = Path(path)
    if not p.exists():
        raise DataError(f"File not found: {p}")
    suffix = p.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return _read_xlsx(p, sheet)
    raw = p.read_text(encoding="utf-8-sig")
    if suffix in (".jsonl", ".ndjson"):
        records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    elif suffix == ".json":
        records = json_records(json.loads(raw))[1]
    else:
        records = [dict(r) for r in csv.DictReader(raw.splitlines(),
                                                   dialect=csv_dialect(raw, suffix))]
    # Each record remembers its place, so a scored copy can be written back to it.
    return [dict(r, __at=i) if isinstance(r, dict) else r for i, r in enumerate(records)]


def csv_dialect(raw: str, suffix: str):
    try:
        return csv.Sniffer().sniff(raw[:8192], delimiters=",;\t|")
    except csv.Error:
        return csv.excel_tab if suffix == ".tsv" else csv.excel


def json_records(data) -> Tuple[Optional[str], list]:
    """The list of records in a .json file, and the key it sits under, if any."""
    if isinstance(data, dict):
        for key in ("data", "results", "records", "rows", "items"):
            if isinstance(data.get(key), list):
                return key, data[key]
    if not isinstance(data, list):
        raise DataError("JSON input must be a list of records (or {data: [...]}).")
    return None, data


_MISSING = {"", "-", "n/a", "na", "null", "none", "nan"}


def _num(value) -> Tuple[Optional[float], bool]:
    """Return (number, had_percent_sign)."""
    if value is None:
        return None, False
    s = str(value).strip().replace(",", "")
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    if s.lower() in _MISSING:
        return None, False
    try:
        return float(s), pct
    except ValueError:
        return None, False


def _clean(value) -> str:
    return "" if value is None else str(value).strip()


# Wide layout: creative_a, creative_b, response_rate_a, response_rate_b, ...
_WIDE = re.compile(r"^(.+?)[\s_\-]+([a-z]|\d{1,2})$")
_WIDE_TEXT = {"creative", "variant", "subject", "subjectline", "message", "text", "copy",
              "version", "content"}
_WIDE_RATE = {"responserate", "rate", "ctr", "clickrate", "openrate", "conversionrate", "cvr"}
_WIDE_SUCC = {"clicks", "uniqueclicks", "opens", "uniqueopens", "conversions", "orders",
              "responses", "successes"}
_WIDE_TRIALS = {"delivered", "sent", "recipients", "sends", "trials", "size", "audience"}


def _wide_layout(headers: List[str]):
    cols = {}  # suffix -> {kind: header}
    for h in headers:
        m = _WIDE.match(str(h).strip().lower())
        if not m:
            continue
        prefix, suffix = norm(m.group(1)), m.group(2)
        kind = ("text" if prefix in _WIDE_TEXT else "rate" if prefix in _WIDE_RATE else
                "successes" if prefix in _WIDE_SUCC else "trials" if prefix in _WIDE_TRIALS
                else None)
        if kind:
            cols.setdefault(suffix, {}).setdefault(kind, h)
    cols = {s: c for s, c in cols.items() if "text" in c}
    return cols if len(cols) >= 2 else None


def _melt(rows: List[dict], wide: dict) -> List[dict]:
    wide_headers = {h for c in wide.values() for h in c.values()}
    out = []
    for i, row in enumerate(rows, 1):
        shared = {k: v for k, v in row.items() if k not in wide_headers}
        for suffix, c in wide.items():
            if not _clean(row.get(c["text"])):
                continue
            r = dict(shared)
            r["__row"] = f"row-{i}"
            r["__variant"] = suffix.upper()
            r["__text"] = row.get(c["text"])
            for kind in ("rate", "successes", "trials"):
                if kind in c:
                    r[f"__{kind}"] = row.get(c[kind])
            out.append(r)
    return out


# --------------------------------------------------------------------------- loading

def _check_workbook_account(rows: List[dict], flag: Optional[str]):
    """Refuse a workbook whose Account cell names another brand than --account.

    A brand in the file wins over the flag, which only fills blanks. In the
    model-evaluation workbook the brand is one cell, B1, often left over from
    the template the workbook was copied from: let it win silently and a run
    given --account "Acme Bank" is scored as whatever B1 still says. Either
    could be the mistake, so neither is picked.
    """
    cell = rows[0].get("__account_cell")
    found = _clean(rows[0].get("Account"))
    if not cell or not flag or not found:
        return
    if found.casefold() != flag.strip().casefold():
        raise DataError(
            f"The workbook's Account cell ({cell}) says {found!r}, but --account says "
            f"{flag.strip()!r}. Persado scores the copy for one brand, so fix whichever "
            f"is wrong: correct the cell, or drop --account to use it.")


def load(path, source: str = "generic", metric: str = "click",
         overrides: Optional[Dict[str, str]] = None, min_trials: float = 0,
         need_outcomes: bool = True, default_channel: Optional[str] = None,
         default_industry: Optional[str] = None, default_account: Optional[str] = None,
         limit: Optional[int] = None, sheet: Optional[str] = None,
         default_country: Optional[str] = None,
         default_language: Optional[str] = None) -> Dataset:
    rows = read_rows(path, sheet)
    if not rows:
        raise DataError(f"No messages found in {path}. Add one row per message with its "
                        f"campaign name.")
    _check_workbook_account(rows, default_account)
    headers = [h for h in rows[0] if not str(h).startswith("__")]
    overrides = dict(overrides or {})
    layout = "long"
    wide = None if "text" in overrides else _wide_layout(headers)
    if wide:
        layout = "wide"
        rows_read = len(rows)
        rows = _melt(rows, wide)
        headers = list(OrderedDict.fromkeys(k for r in rows for k in r))
        forced = {"variant": "__variant", "text": "__text"}
        for kind, f in (("rate", "rate"), ("successes", "successes"), ("trials", "delivered")):
            if any(f"__{kind}" in r for r in rows):
                forced[f] = f"__{kind}"
        mapping = resolve_mapping([h for h in headers if not h.startswith("__")],
                                  source, metric, overrides)
        for f in ("variant", "text", "rate", "successes", "delivered", "sent"):
            mapping.pop(f, None)
        mapping.update(forced)
        mapping.setdefault("experiment", "__row")
    else:
        rows_read = len(rows)
        mapping = resolve_mapping(headers, source, metric, overrides)

    if "experiment" not in mapping or "text" not in mapping:
        missing = [f for f in ("experiment", "text") if f not in mapping]
        raise DataError(
            f"Could not find a column for: {', '.join(missing)}.\n"
            f"Columns in file: {', '.join(headers)}\n"
            f"Tell the loader which to use, e.g. --map experiment=\"Campaign Name\" "
            f"--map text=\"Subject\"")
    has_counts_cols = "successes" in mapping and ("delivered" in mapping or "sent" in mapping)
    if need_outcomes and not has_counts_cols and "rate" not in mapping:
        raise DataError(
            f"No outcome columns found for metric '{metric}'. Need counts "
            f"(successes + delivered/sent) or a rate.\nColumns in file: {', '.join(headers)}\n"
            f"Use --map successes=<col> --map delivered=<col>, or --map rate=<col>, "
            f"or pick another --metric.")

    # A rate column written as 12.5 (percent) rather than 0.125
    rate_scale = 1.0
    if "rate" in mapping:
        vals = [_num(r.get(mapping["rate"])) for r in rows]
        if any(v is not None and not pct and v > 1 for v, pct in vals):
            rate_scale = 0.01

    set_aside = Counter()
    groups: "OrderedDict[str, OrderedDict]" = OrderedDict()
    for row in rows:
        eid = _clean(row.get(mapping["experiment"]))
        fields = tuple((f, _clean(row.get(mapping[f]))) for f in TOUCHPOINTS
                       if f in mapping and _clean(row.get(mapping[f])))
        if not eid or not fields or fields[0][0] != "text":
            set_aside["rows without an experiment id or content"] += 1
            continue
        g = groups.setdefault(eid, OrderedDict())
        agg = g.setdefault(fields, {"fields": fields, "row": row, "s": 0.0, "t": 0.0,
                                    "counts": True, "rates": [], "n": 0, "at": []})
        agg["n"] += 1
        agg["at"].append((row.get("__at"), row.get("__variant")))
        s = _num(row.get(mapping.get("successes")))[0] if "successes" in mapping else None
        t = None
        for f in ("delivered", "sent"):
            if f in mapping and t is None:
                t = _num(row.get(mapping[f]))[0]
        if s is not None and t is not None and t > 0:
            agg["s"] += s
            agg["t"] += t
        else:
            agg["counts"] = False
            if "rate" in mapping:
                v, pct = _num(row.get(mapping["rate"]))
                if v is not None:
                    agg["rates"].append(v / 100 if pct else v * rate_scale)

    experiments, outcomes, raw, placement = [], {}, {}, {}
    for eid, g in groups.items():
        if len(g) < 2:
            set_aside["not an A/B test (one distinct creative)"] += 1
            continue
        variants, outs, ok, impossible = [], {}, True, True
        seen_ids, placed = set(), {}
        for agg in g.values():
            vid = _clean(agg["row"].get(mapping["variant"])) if "variant" in mapping else ""
            if not vid or vid in seen_ids or agg["n"] > 1:
                vid = "v" + hashlib.sha1(json.dumps(agg["fields"]).encode()).hexdigest()[:10]
            seen_ids.add(vid)
            variants.append(Variant(vid, agg["fields"]))
            raw[(eid, vid)] = agg["row"]
            placed.update({at: (eid, vid) for at in agg["at"]})
            if agg["counts"] and agg["s"] > agg["t"]:
                # More responses than deliveries: the two columns are the wrong way
                # round, or one of them means something else. The workbook leaves
                # such a row's rate blank rather than ranking a 112% click rate.
                ok = impossible = False
            elif agg["counts"]:
                outs[vid] = Outcome(agg["s"] / agg["t"], agg["s"], agg["t"])
            elif len(agg["rates"]) == 1 and agg["n"] == 1:
                outs[vid] = Outcome(agg["rates"][0])
            else:
                ok = False
        if need_outcomes:
            if not ok:
                set_aside["more responses than deliveries for a variant" if not impossible
                          else "missing or unusable outcome for a variant"] += 1
                continue
            if min_trials and any(o.trials is None or o.trials < min_trials
                                  for o in outs.values()):
                set_aside[f"a variant has fewer than {min_trials:g} deliveries"] += 1
                continue
            if len({o.rate for o in outs.values()}) == 1:
                set_aside["all variants tied (no winner)"] += 1
                continue
            outcomes[eid] = outs
        first = next(iter(g.values()))["row"]
        experiments.append(BlindExperiment(
            eid, tuple(variants),
            _clean(first.get(mapping.get("channel"))) or default_channel,
            _clean(first.get(mapping.get("industry"))) or default_industry,
            _clean(first.get(mapping.get("account"))) or default_account,
            _clean(first.get(mapping.get("country"))) or default_country,
            _clean(first.get(mapping.get("language"))) or default_language))
        placement.update(placed)
        if limit and len(experiments) >= limit:
            break

    return Dataset(experiments, outcomes, mapping, source, metric, layout, rows_read,
                   len(groups), set_aside, raw, placement,
                   list(OrderedDict.fromkeys(r.get("__at") for r in rows)),
                   wide, Path(path), sheet)
