#!/usr/bin/env python3
"""run_case -- turn a case directory (case.json + task.md + PDF) into a result.

    python run_case.py run                 # parse, scaffold result.json
    python run_case.py set FIELD=VALUE     # record an answer with citations
    python run_case.py check               # verify result.json against contract

The split matters: parsing is deterministic and arithmetic; answering the task
is the agent's job.  ``run`` does all the mechanical work and hands the agent a
brief, ``set`` records each answer together with the page/block that supports
it, and ``check`` refuses to call the result complete while contract fields are
still empty.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_INPUTS = ["/input", "./input", "./case"]
DEFAULT_OUTPUTS = ["/app/output", "./output"]

FIELD_KEYS = ["output_contract", "outputContract", "expected_output", "expectedOutput",
              "output_schema", "outputSchema", "deliverables", "required_fields",
              "requiredFields", "answers", "fields"]
TASK_KEYS = ["task", "prompt", "question", "instruction", "instructions", "request",
             "task_text", "taskText", "description"]
ID_KEYS = ["case_id", "caseId", "id", "slug", "name", "case"]
MATERIAL_KEYS = ["material", "materials", "files", "file", "documents", "document",
                 "inputs", "input", "artifacts", "attachment", "attachments", "pdf"]


# --------------------------------------------------------------------------- #
# discovery
# --------------------------------------------------------------------------- #

def find_dir(cands: list[str], explicit: str | None) -> str | None:
    if explicit:
        return explicit if os.path.isdir(explicit) else None
    env = os.environ.get("CASE_INPUT_DIR") or os.environ.get("CASE_OUTPUT_DIR")
    if env and os.path.isdir(env):
        return env
    for c in cands:
        if os.path.isdir(c):
            return c
    return None


def load_case(indir: str | None) -> dict:
    if not indir:
        return {}
    for name in ("case.json", "input.json", "task.json", "case.yaml"):
        p = os.path.join(indir, name)
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as fh:
                    if name.endswith(".yaml"):
                        try:
                            import yaml  # type: ignore
                            return yaml.safe_load(fh) or {}
                        except Exception:
                            continue
                    return json.load(fh) or {}
            except Exception as exc:
                print(f"WARN unreadable {p}: {exc}", file=sys.stderr)
    return {}


def pick(d: dict, keys: list[str]):
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k], k
    return None, None


def walk_strings(obj, out: list[str], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            walk_strings(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            walk_strings(v, out, depth + 1)


def discover_pdfs(indir: str | None, case: dict) -> list[str]:
    found: list[str] = []
    strs: list[str] = []
    walk_strings(case, strs)
    for s in strs:
        if s.lower().endswith(".pdf"):
            for base in ([indir] if indir else []) + [".", os.getcwd()]:
                p = s if os.path.isabs(s) else os.path.join(base, s)
                if os.path.exists(p):
                    found.append(os.path.abspath(p))
                    break
    if indir and os.path.isdir(indir):
        for root, _, files in os.walk(indir):
            for f in sorted(files):
                if f.lower().endswith(".pdf"):
                    found.append(os.path.abspath(os.path.join(root, f)))
    seen, out = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def normalise_contract(case: dict) -> list[dict]:
    """Return [{'name','description','type'}] for every declared output field."""
    raw, key = pick(case, FIELD_KEYS)
    fields: list[dict] = []
    if raw is None:
        return fields
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                fields.append({"name": item, "description": None, "type": None})
            elif isinstance(item, dict):
                nm = item.get("name") or item.get("field") or item.get("id") or item.get("key")
                if nm:
                    fields.append({"name": str(nm),
                                   "description": item.get("description") or item.get("desc"),
                                   "type": item.get("type")})
    elif isinstance(raw, dict):
        inner, _ = pick(raw, ["fields", "properties", "required", "items"])
        if inner is not None:
            for item in (inner if isinstance(inner, list) else list(inner)):
                if isinstance(item, str):
                    desc = raw.get(item) if isinstance(raw.get(item), str) else None
                    fields.append({"name": item, "description": desc, "type": None})
                elif isinstance(item, dict):
                    nm = item.get("name") or item.get("id")
                    if nm:
                        fields.append({"name": nm, "description": item.get("description"),
                                       "type": item.get("type")})
        else:
            for k, v in raw.items():
                fields.append({"name": str(k),
                               "description": v if isinstance(v, str) else None,
                               "type": None})
    return fields


def task_text(indir: str | None, case: dict) -> str:
    t, _ = pick(case, TASK_KEYS)
    parts = []
    if isinstance(t, str):
        parts.append(t)
    elif isinstance(t, list):
        parts.extend(str(x) for x in t)
    if indir:
        for name in ("task.md", "prompt.md", "README.md", "task.txt", "question.md"):
            p = os.path.join(indir, name)
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8-sig") as fh:
                        parts.append(fh.read())
                except Exception:
                    pass
    return "\n\n".join(dict.fromkeys(p for p in parts if p)).strip()


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

def cmd_run(args) -> int:
    from pdfcore import parse_to_files
    from pdfcore.engines import PDFError

    indir = find_dir(DEFAULT_INPUTS, args.input)
    outdir = args.output or (os.environ.get("CASE_OUTPUT_DIR")
                             or next((d for d in DEFAULT_OUTPUTS if d.startswith("/app")), "./output"))
    os.makedirs(outdir, exist_ok=True)

    case = load_case(indir)
    cid, cid_key = pick(case, ID_KEYS)
    if not cid:
        cid = os.path.basename(os.path.abspath(indir)) if indir else "unknown-case"
    contract = normalise_contract(case)
    task = task_text(indir, case)
    pdfs = discover_pdfs(indir, case)

    result: dict = {
        "case_id": str(cid),
        "status": "cannot_answer",
        "status_reason": "",
        "input": {
            "input_dir": os.path.abspath(indir) if indir else None,
            "case_json": "loaded" if case else "absent",
            "pdfs": pdfs,
            "task_chars": len(task),
            "contract_fields": [f["name"] for f in contract],
        },
        "result": {f["name"]: None for f in contract},
        "evidence": {},
        "document": None,
        "uncertainty": [],
        "sources": [],
        "change_log": [{"step": "run_case", "action": "scaffold", "note": "parse stage"}],
    }

    if not pdfs:
        result["status_reason"] = "no PDF found under the case input"
        result["uncertainty"].append({"code": "no_input", "detail": result["status_reason"]})
        _write(outdir, result, None)
        print("STATUS cannot_answer: no PDF found")
        return 2

    # biggest PDF is almost always the paper; parse all but treat the first as main
    pdfs.sort(key=lambda p: -os.path.getsize(p))
    main = pdfs[0]
    docs = []
    for p in pdfs[: args.max_pdfs]:
        stem = "document" if os.path.abspath(p) == main else \
            os.path.splitext(os.path.basename(p))[0]
        try:
            d = parse_to_files(p, outdir, stem=stem,
                               prefer=args.prefer, ocr="auto",
                               geometric_tables=not args.no_geometric_tables)
            docs.append(d)
        except PDFError as exc:
            result["uncertainty"].append({"code": exc.code, "file": p, "detail": exc.detail})
        except Exception as exc:
            result["uncertainty"].append({"code": "parse_failed", "file": p,
                                          "detail": f"{type(exc).__name__}: {exc}"})

    if not docs:
        result["status"] = "cannot_answer"
        result["status_reason"] = "every PDF in the case failed to parse"
        _write(outdir, result, None)
        print("STATUS cannot_answer: all PDFs failed")
        return 3

    maindoc = next((d for d in docs if os.path.abspath(d["input"]["path"]) == main), docs[0])
    result["document"] = {
        "parsed": maindoc["_written"]["json"],
        "markdown": maindoc["_written"]["md"],
        "anchored_markdown": maindoc["_written"]["anchored"],
        "pages": maindoc["stats"]["pages"],
        "blocks": maindoc["stats"]["blocks"],
        "tables": maindoc["stats"]["tables"],
        "figures": maindoc["stats"]["figures"],
        "equations": maindoc["stats"]["equations"],
        "engine": maindoc["engine"]["name"],
        "coverage": {k: maindoc["coverage"][k] for k in
                     ("chars_extracted", "chars_in_body", "chars_in_furniture",
                      "chars_in_tables", "chars_unplaced", "pages_needing_ocr")},
        "all_documents": [d["_written"]["json"] for d in docs],
    }
    result["uncertainty"].extend(maindoc["uncertainties"][:80])
    result["sources"].append({
        "kind": "pdf", "path": maindoc["input"]["path"],
        "sha256": maindoc["input"]["sha256"], "pages": maindoc["input"]["pages"],
    })

    missing = [f["name"] for f in contract if result["result"].get(f["name"]) is None]
    if contract and not missing:
        result["status"] = "success"
        result["status_reason"] = "all contract fields populated"
    else:
        result["status"] = "partial"
        result["status_reason"] = (
            "document parsed and anchored; "
            + (f"{len(missing)} contract field(s) still need an answer: {missing}"
               if missing else "no output_contract declared, review the task text"))
    _write(outdir, result, maindoc, task)
    print_brief(maindoc, result, outdir, task)
    return 0


def _write(outdir: str, result: dict, doc: dict | None, task: str = "") -> None:
    result["change_log"].append({
        "step": "write", "action": "result.json",
        "note": f"status={result['status']}",
    })
    p = os.path.join(outdir, "result.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    if task:
        with open(os.path.join(outdir, "TASK.md"), "w", encoding="utf-8") as fh:
            fh.write(task)
    if doc:
        _selfcheck_md(doc, outdir)


def _selfcheck_md(doc: dict, outdir: str) -> None:
    cov = doc["coverage"]
    lines = [
        "# Parse self-check",
        "",
        f"- engine: `{doc['engine']['name']}` {doc['engine'].get('version', '')}"
        + ("  **DEGRADED**" if cov.get("degraded") else ""),
        f"- pages: {doc['stats']['pages']}",
        f"- blocks: {doc['stats']['blocks']}  headings: {doc['stats']['headings']}",
        f"- tables: {doc['stats']['tables']}  figures: {doc['stats']['figures']}"
        f"  equations: {doc['stats']['equations']}",
        f"- characters: {cov['chars_extracted']} extracted = "
        f"{cov['chars_in_body']} body + {cov['chars_in_furniture']} furniture + "
        f"{cov['chars_in_tables']} table + **{cov['chars_unplaced']} unplaced**",
        "",
        "`chars_unplaced` must be ~0: it counts extracted characters that did not "
        "land in any block.  A large value means text was dropped.",
        "",
    ]
    if cov["pages_needing_ocr"]:
        lines.append(f"- pages with no text layer (OCR needed): {cov['pages_needing_ocr']}")
    if doc["uncertainties"]:
        lines.append("")
        lines.append("## Uncertainties")
        seen = set()
        for u in doc["uncertainties"]:
            k = (u.get("code"), u.get("page"))
            if k in seen:
                continue
            seen.add(k)
            lines.append(f"- `{u.get('code')}` p{u.get('page', '-')}: "
                         f"{str(u.get('detail'))[:200]}")
    with open(os.path.join(outdir, "SELFCHECK.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def print_brief(doc: dict, result: dict, outdir: str, task: str) -> None:
    print(f"CASE {result['case_id']}  status={result['status']}")
    print(f"OUTPUT {os.path.abspath(outdir)}")
    print(f"DOC pages={doc['stats']['pages']} blocks={doc['stats']['blocks']} "
          f"tables={doc['stats']['tables']} figures={doc['stats']['figures']} "
          f"equations={doc['stats']['equations']}")
    cov = doc["coverage"]
    print(f"COVERAGE unplaced_chars={cov['chars_unplaced']}")
    if cov["pages_needing_ocr"]:
        print(f"WARN no text layer on pages {cov['pages_needing_ocr'][:15]}")
    fields = [f for f in result["result"]]
    if fields:
        print("CONTRACT FIELDS: " + ", ".join(fields))
    if task:
        head = task.strip().splitlines()[:6]
        print("TASK (first lines):")
        for h in head:
            print("  " + h[:200])
    print("\nNEXT: read the brief, then for each contract field run")
    print("  python run_case.py set FIELD='answer' --cite 'p3:b12' --cite 'p5:table:p5t1'")
    print("then `python run_case.py check`.")


def cmd_set(args) -> int:
    outdir = args.output or _guess_outdir()
    p = os.path.join(outdir, "result.json")
    if not os.path.exists(p):
        print(f"ERROR no result.json in {outdir}; run `run_case.py run` first",
              file=sys.stderr)
        return 2
    with open(p, encoding="utf-8-sig") as fh:
        result = json.load(fh)
    n = 0
    for pair in args.pairs:
        if "=" not in pair:
            print(f"WARN ignoring {pair!r}: expected FIELD=VALUE", file=sys.stderr)
            continue
        k, v = pair.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        result.setdefault("result", {})[k] = _maybe_json(v)
        docpath = (result.get("document") or {}).get("parsed") or \
            os.path.join(outdir, "document.json")
        cites = [{"ref": c, "resolved": _resolve_cite(c, docpath)} for c in (args.cite or [])]
        result.setdefault("evidence", {})[k] = cites
        n += 1
    missing = [k for k, v in result.get("result", {}).items() if v is None]
    contract = result.get("input", {}).get("contract_fields") or list(result.get("result", {}))
    if contract and all(result["result"].get(f) is not None for f in contract):
        result["status"] = "success"
        result["status_reason"] = "all contract fields populated"
    else:
        result["status"] = "partial"
        result["status_reason"] = f"{len(missing)} field(s) still empty: {missing}"
    result.setdefault("change_log", []).append({
        "step": "set", "action": "fill fields",
        "fields": [p.split("=", 1)[0] for p in args.pairs if "=" in p],
    })
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print(f"OK wrote {n} field(s); status={result['status']}")
    if missing:
        print("STILL EMPTY: " + ", ".join(missing))
    return 0


def _maybe_json(v: str):
    s = v.strip()
    if s[:1] in "[{" and s[-1:] in "]}":
        try:
            return json.loads(s)
        except Exception:
            return v
    return v


def _resolve_cite(ref: str, docpath: str) -> bool:
    """Check a citation like p3:b12 / p5:table:p5t1 / p3 against the parsed document."""
    if not ref.startswith("p"):
        return False
    if not os.path.exists(docpath):
        return False
    try:
        with open(docpath, encoding="utf-8-sig") as fh:
            doc = json.load(fh)
    except Exception:
        return False
    parts = ref.split(":")
    try:
        page = int(re.sub(r"\D", "", parts[0]) or 0)
    except Exception:
        return False
    block = parts[1] if len(parts) > 1 else None
    if block and block.isdigit():
        want = f"b{block}"
        return any(b["block_id"] == want and b["page"] == page for b in doc["blocks"])
    if len(parts) > 2:
        tid = parts[2]
        return any(t["table_id"] == tid and t["page"] == page for t in doc["tables"])
    return 1 <= page <= doc["stats"]["pages"]


def cmd_check(args) -> int:
    outdir = args.output or _guess_outdir()
    p = os.path.join(outdir, "result.json")
    if not os.path.exists(p):
        print(f"ERROR no result.json in {outdir}", file=sys.stderr)
        return 2
    with open(p, encoding="utf-8-sig") as fh:
        result = json.load(fh)
    problems: list[str] = []
    for k in ("case_id", "status", "result", "evidence", "sources", "change_log"):
        if k not in result:
            problems.append(f"missing top-level key {k!r}")
    contract = result.get("input", {}).get("contract_fields") or []
    for f in contract:
        if result.get("result", {}).get(f) is None:
            problems.append(f"contract field {f!r} is empty")
        if not result.get("evidence", {}).get(f):
            problems.append(f"contract field {f!r} has no citation")
    for f, cites in (result.get("evidence") or {}).items():
        for c in cites:
            if not c.get("resolved"):
                problems.append(f"{f}: citation {c.get('ref')!r} does not resolve "
                                f"to a block/table/page in document.json")
    for u in result.get("uncertainty", []):
        if u.get("code") in ("no_text_layer", "degraded_engine") and result.get("status") == "success":
            problems.append("status is success but the run has unresolved "
                            f"uncertainty {u.get('code')}")
            break
    if problems:
        print("CHECK FAILED")
        for x in dict.fromkeys(problems):
            print("  - " + x)
        return 1
    print(f"CHECK OK  case={result['case_id']} status={result['status']} "
          f"fields={len(contract)}")
    return 0


def _guess_outdir() -> str:
    if os.environ.get("CASE_OUTPUT_DIR"):
        return os.environ["CASE_OUTPUT_DIR"]
    for d in DEFAULT_OUTPUTS:
        if os.path.isdir(d):
            return d
    return "./output"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="run_case", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("run", help="parse the case and scaffold result.json")
    p.add_argument("--input", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--prefer", default=None)
    p.add_argument("--no-geometric-tables", action="store_true")
    p.add_argument("--max-pdfs", type=int, default=3)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("set", help="record answers with citations")
    p.add_argument("pairs", nargs="+", help="FIELD=VALUE ...")
    p.add_argument("--cite", action="append", default=[],
                   help="citation ref, repeatable: p3:b12 or p5:table:p5t1 or p3")
    p.add_argument("--output", default=None)
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("check", help="verify result.json")
    p.add_argument("--output", default=None)
    p.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        args = ap.parse_args(["run"] + list(argv or []))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
