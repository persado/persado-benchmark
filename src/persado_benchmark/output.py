"""The input file written back with each scorer's score beside each message.

The copy keeps the format it was read in, every original cell unchanged and in
order, and adds one column per scorer after the last: ``persado_score``, and
one more for each baseline (``llm_score``, ...). A wide file, one test per row,
gets one per message instead: ``persado_score_a``, ``persado_score_b``. A
message's score is the average of its runs.

Scorers that read their scores from the file itself (``column:``, ``workbook``)
are not written back: their scores are already in it.

A row gets no score when it was not scored: set aside (a campaign with a single
message, a missing result) or a test the scorer failed on. Its cell stays
empty (``null`` in JSON). An empty cell is not a zero, and writing one would
rank a message nobody scored.

The model-evaluation workbook is filled in rather than given a column: each
scorer's runs go into a model block's Run 1..Run 5 columns, so the workbook's
own formulas compute the headline. The scorer under test fills the first block
(Persado's), the baselines the next ones in order (`--baseline default` the
Opus and Astra blocks it is named after), and a block filled by a scorer of
another name is renamed after it. A scorer with no block left goes on a sheet
of its own.

The copy is written after the predictions are locked and is not part of the
lock: ``predictions.jsonl`` stays the record of what was predicted.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .data import Dataset, csv_dialect, json_records, workbook_layout, xlsx_sheet

OTHER_SHEET = "Other scorers"


def column_name(scorer: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", scorer.lower()).strip("_")
    return slug if slug.endswith("score") else f"{slug}_score"


def _value(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


def _runs_by_message(ds: Dataset, preds: dict) -> Dict[str, Dict[Tuple[str, str], list]]:
    """scorer -> (experiment, variant) -> that message's score in each run."""
    by_id = {e.id: e for e in ds.experiments}
    out = {}
    for scorer, per_exp in preds.items():
        out[scorer] = {}
        for eid, runs in per_exp.items():
            for i, v in enumerate(by_id[eid].variants):
                out[scorer][(eid, v.id)] = [r[i] for r in runs]
    return out


def _mean(runs: list):
    got = [x for x in runs if x is not None]
    return _value(sum(got) / len(got)) if got else None


def _scores(ds: Dataset, preds: dict) -> Dict[str, Dict[Tuple[str, str], object]]:
    return {s: {k: _mean(r) for k, r in m.items()}
            for s, m in _runs_by_message(ds, preds).items()}


def scored_name(src: Path) -> str:
    """ab_tests.csv -> ab_tests_scored.csv. A scored file scored again keeps
    its name rather than growing a second suffix."""
    stem = src.stem if src.stem.endswith("_scored") else f"{src.stem}_scored"
    return stem + src.suffix


def write_scored(ds: Dataset, preds: dict, out_dir,
                 blocks: Optional[List[Optional[str]]] = None) -> Tuple[Path, str]:
    """Write ``<input name>_scored.<ext>`` into ``out_dir``; return its path and
    what it holds.

    ``preds`` holds only scorers whose scores are new: a scorer that read its
    scores from this file (``column:``, ``workbook``) has nothing to add.
    ``blocks`` names the scorer for each model block of a workbook, None where
    a block is left as it is; without it, the scorer named Persado takes the
    first block and the others the next ones in order.
    """
    src = ds.path
    suffix = src.suffix.lower()
    dest = Path(out_dir) / scored_name(src)
    what = ", ".join(column_name(s) for s in preds)
    if suffix in (".xlsx", ".xlsm"):
        lost = _not_carried_over(src)
        filled = _xlsx(ds, preds, src, dest, blocks)
        if filled is not None:
            placed, others = filled
            what = " · ".join([f"{name} in {where}" for name, where in placed]
                              + ([f"{', '.join(column_name(s) for s in others)} on the "
                                  f"'{OTHER_SHEET}' sheet"] if others else []))
        if lost:
            what += f". Not carried over: {lost}; the original file still has them"
    elif suffix in (".jsonl", ".ndjson"):
        _jsonl(ds, preds, src, dest)
    elif suffix == ".json":
        _json(ds, preds, src, dest)
    else:
        _csv(ds, preds, src, dest, suffix)
    return dest, what


# ------------------------------------------------------------------ the new columns

def _new_columns(ds: Dataset, headers: List[str], scorers: List[str]):
    """The new columns, as [(after header, name, scorer, wide suffix)], all after
    the last column. A wide file groups its columns by kind (creative_a,
    creative_b, then clicks_a, clicks_b), so its scores follow suit:
    persado_score_a, persado_score_b."""
    after = headers[-1] if headers else None
    if not ds.wide:
        return [(after, column_name(s), s, None) for s in scorers]
    return [(after, f"{column_name(s)}_{cols['text'][-len(suffix):]}", s, suffix.upper())
            for s in scorers for suffix, cols in ds.wide.items()]


def _cell(scores, ds: Dataset, at, scorer: str, suffix: Optional[str]):
    key = ds.placement.get((at, suffix))
    return None if key is None else scores[scorer].get(key)


def _layout(headers: List[str], new) -> List[object]:
    """Output column order: original headers, each new column after its anchor.
    A new column whose name is already a header (a scored file scored again)
    keeps that header's place instead of being added twice."""
    existing = set(headers)
    order: List[object] = []
    for h in headers:
        order.append(next((n for n in new if n[1] == h), h))
        order += [n for n in new if n[0] == h and n[1] not in existing]
    if not headers:
        order += list(new)
    return order


# ------------------------------------------------------------------------ formats

def _csv(ds, preds, src: Path, dest: Path, suffix: str):
    raw = src.read_text(encoding="utf-8-sig")
    dialect = csv_dialect(raw, suffix)
    reader = csv.reader(raw.splitlines(), dialect=dialect)
    headers = next(reader, [])
    scores = _scores(ds, preds)
    order = _layout(headers, _new_columns(ds, headers, list(preds)))
    buf = io.StringIO()
    w = csv.writer(buf, dialect=dialect)
    w.writerow([c if isinstance(c, str) else c[1] for c in order])
    i = 0
    for row in reader:
        if row == []:            # csv.DictReader skips these too, so no index is spent
            w.writerow(row)
            continue
        cells = dict(zip(headers, row))
        line = []
        for c in order:
            if isinstance(c, str):
                line.append(cells.get(c, ""))
            else:
                v = _cell(scores, ds, i, c[2], c[3])
                line.append("" if v is None else v)
        w.writerow(line + row[len(headers):])   # cells beyond the header, kept as found
        i += 1
    dest.write_text(buf.getvalue(), encoding="utf-8")


def _with_scores(rec: dict, at, ds, scores, new) -> dict:
    keys = list(rec)
    out = {}
    for c in _layout(keys, [n for n in new]):
        if isinstance(c, str):
            out[c] = rec[c]
        else:
            out[c[1]] = _cell(scores, ds, at, c[2], c[3])
    return out


def _records(ds, preds, records: list) -> list:
    scores = _scores(ds, preds)
    out = []
    for i, rec in enumerate(records):
        if isinstance(rec, dict):
            rec = _with_scores(rec, i, ds, scores, _new_columns(ds, list(rec), list(preds)))
        out.append(rec)
    return out


def _json(ds, preds, src: Path, dest: Path):
    data = json.loads(src.read_text(encoding="utf-8-sig"))
    key, records = json_records(data)
    scored = _records(ds, preds, records)
    if key is None:
        data = scored
    else:
        data[key] = scored
    dest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _jsonl(ds, preds, src: Path, dest: Path):
    lines = src.read_text(encoding="utf-8-sig").splitlines()
    records = [json.loads(l) for l in lines if l.strip()]
    scored = iter(_records(ds, preds, records))
    out = [json.dumps(next(scored), ensure_ascii=False) if l.strip() else l for l in lines]
    dest.write_text("\n".join(out) + "\n", encoding="utf-8")


def _not_carried_over(src: Path) -> str:
    """What openpyxl cannot write back: it keeps cells, formulas, styles and
    conditional formatting, but drops charts and pictures. Said out loud, so
    nobody sends a client a copy that silently lost their chart."""
    import zipfile
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
    found = [label for part, label in (("xl/charts/", "charts"), ("xl/media/", "pictures"))
             if any(n.startswith(part) for n in names)]
    return " and ".join(found)


def _xlsx(ds, preds, src: Path, dest: Path, blocks=None):
    import openpyxl
    keep_vba = src.suffix.lower() == ".xlsm"
    wb = openpyxl.load_workbook(src, keep_vba=keep_vba)   # formulas kept, not their values
    ws = wb[xlsx_sheet(wb, ds.sheet, src)]
    lay = workbook_layout(ws)
    filled = None
    if lay:
        filled = _fill_workbook(ds, preds, src, wb, ws, lay, blocks)
    else:
        _append_columns(ds, preds, ws)
    wb.save(dest)
    return filled


def _append_columns(ds, preds, ws):
    headers = [str(c.value) if c.value is not None else f"col{i}"
               for i, c in enumerate(ws[1])]
    scores = _scores(ds, preds)
    col = {h: i + 1 for i, h in enumerate(headers)}
    for _, name, scorer, suffix in _new_columns(ds, headers, list(preds)):
        if name not in col:
            col[name] = ws.max_column + 1
            ws.cell(1, col[name], name)
        for at in ds.locations:                       # the sheet row of each record
            # .value, not ws.cell(..., value): openpyxl ignores a None passed there,
            # which would leave an earlier score in a row this run did not score.
            ws.cell(at, col[name]).value = _cell(scores, ds, at, scorer, suffix)


def _fill_workbook(ds, preds, src: Path, wb, ws, lay, blocks=None):
    """Each scorer's runs into its model block, where the workbook's formulas
    read them. Returns [(scorer, where)] and the scorers left without a block."""
    models = lay["models"]
    if blocks is None:
        blocks = ["Persado" if "Persado" in preds else None] + [None] * (len(models) - 1)
        for name in [s for s in preds if s not in blocks]:
            free = next((j for j in range(1, len(blocks)) if blocks[j] is None), None)
            if free is None:
                break
            blocks[free] = name
    blocks = [b if b in preds else None for b in (list(blocks) + [None] * len(models))]
    runs = _runs_by_message(ds, preds)
    placed = []
    for j, (model, c0) in enumerate(zip(models, lay["runs"])):
        name = blocks[j]
        if name is None:
            continue
        for at in ds.locations:
            key = ds.placement.get((at, None))
            got = runs[name].get(key) if key else None
            for i in range(5):
                # Every run cell is rewritten, so no earlier scoring is left mixed in.
                v = got[i] if got and i < len(got) else None
                ws.cell(at, c0 + i).value = None if v is None else _value(v)
        if name != model:
            _rename(ws, lay, model, name)
        placed.append((name, f"the {model} block" if name == model
                       else f"the block that was {model}'s"))
    others = [s for s in preds if s not in blocks[:len(models)]]
    if others:
        _other_scorers(ds, preds, src, wb, others)
    return placed, others


def _rename(ws, lay, old: str, new: str):
    """A block's name, wherever the sheet prints it: the headline's column
    label, the table titles above it and its column headers. Only those rows,
    so prose elsewhere is never rewritten."""
    h = lay["header"]
    for r in (6, h - 1, h):
        for cell in ws[r]:
            v = cell.value
            if isinstance(v, str) and not v.startswith("=") and old in v:
                cell.value = v.replace(old, new)


def _other_scorers(ds, preds, src: Path, wb, scorers: List[str]):
    """Scorers the workbook has no columns for, on a sheet of their own,
    row for row with the messages."""
    import openpyxl
    values = openpyxl.load_workbook(src, data_only=True)
    sheet = values[xlsx_sheet(values, ds.sheet, src)]
    if sheet.title == "Score vs Response" and "Enter messages" in values.sheetnames:
        sheet = values["Enter messages"]          # where the reader took the messages from
    if OTHER_SHEET in wb.sheetnames:
        del wb[OTHER_SHEET]
    ws = wb.create_sheet(OTHER_SHEET)
    ws.append(["Campaign", "Marketing message"] + [column_name(s) for s in scorers])
    scores = _scores(ds, preds)
    for at in ds.locations:
        ws.append([sheet.cell(at, 1).value, sheet.cell(at, 2).value]
                  + [_cell(scores, ds, at, s, None) for s in scorers])
