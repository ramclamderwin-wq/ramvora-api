"""Score RAMVORA on Invoice Extraction Benchmark v1 with the QA tester's rules.

numbers: equal at 2 decimals; text: case/space-insensitive; supplier: first 8 chars;
dates: exact ISO. Split: dev = sha256(doc_id) even, holdout = odd (fixed, never tuned on).
Usage: score.py <bench corpus/v1> <cache dir> <out json> [--refresh]
"""
import hashlib, json, os, re, sys, glob, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("DATABASE_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "benchmark.db"))
from app.main import _process_file, _process_file_with_info, _find_invoices
from app.extraction import extract_invoice_fields

corpus, cache, out = sys.argv[1], sys.argv[2], sys.argv[3]
refresh = "--refresh" in sys.argv
os.makedirs(cache, exist_ok=True)
norm = lambda s: re.sub(r"\s+", " ", str(s or "")).strip().lower()

def split(doc_id): return "dev" if int(hashlib.sha256(doc_id.encode()).hexdigest(), 16) % 2 == 0 else "holdout"

def num_eq(a, b):
    if a is None or b is None: return a is None and b is None
    try: return round(float(a), 2) == round(float(b), 2)
    except ValueError: return False

# QA addendum 9: files holding several invoices are split the way the API splits them; the
# main table scores the first invoice (the API's top-level fields), and a second table scores
# every invoice against benchmarks/multi_invoice_expected.json.
MULTI = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "benchmarks",
                                    "multi_invoice_expected.json")))
multi_rows = []


def page_texts(path):
    try:
        _, _, _, _, info = _process_file_with_info(open(path, "rb").read(), ".pdf", os.path.basename(path))
        return info.page_texts or []
    except Exception:
        return []


def score_fields(got, exp):
    out = {}
    for ours, theirs in FIELDS.items():
        e, g = exp.get(theirs), got.get(ours)
        if ours in ("total", "subtotal", "tax"):
            out[ours] = num_eq(g, e) if e is not None else None
        elif ours == "supplier_name":
            out[ours] = (norm(g)[:8] == norm(e)[:8]) if e else None
        else:
            out[ours] = (norm(g) == norm(e)) if e else None
    return out


FIELDS = {"total": "total", "subtotal": "subtotal", "tax": "tax", "invoice_number": "invoice_number",
          "invoice_date": "invoice_date", "currency": "currency", "supplier_name": "vendor_name"}
rows = []
for ans_path in sorted(glob.glob(corpus + "/answers/*.json")):
    a = json.load(open(ans_path)); exp = a["expected"]; doc = a["doc_id"]
    tpath = os.path.join(cache, doc + ".txt")
    if refresh or not os.path.exists(tpath):
        f = os.path.join(corpus, a["file"])
        try:
            text, ocr, *_ = _process_file(open(f, "rb").read(), os.path.splitext(f)[1].lower(), os.path.basename(f))
        except Exception as e:
            text = ""; print("ERR", doc, getattr(e, "status_code", ""), str(getattr(e, "detail", e))[:80], file=sys.stderr)
        open(tpath, "w").write(text)
    text = open(tpath).read()
    r = extract_invoice_fields(text) if text.strip() else {"fields": {}, "warnings": [], "review_required": True}
    pages = page_texts(os.path.join(corpus, a["file"])) if a["file"].endswith(".pdf") and a.get("pages", 1) > 1 else []
    split_ = _find_invoices(pages) if pages else None
    if split_ is not None and split_.multiple:
        parts = ([extract_invoice_fields("\n".join(pages[s - 1:e])) for s, e in split_.ranges]
                 if not split_.uncertain else [r])
        r = dict(parts[0]); r["review_required"] = True   # the API flags every multi-invoice file
        if doc in MULTI:
            want = [exp if w.get("from_manifest") else w for w in MULTI[doc]]
            for k, w in enumerate(want):
                got_k = parts[k]["fields"] if k < len(parts) else {}
                multi_rows.append({"doc": doc, "invoice": k + 1, "found": k < len(parts), **score_fields(got_k, w)})
    got = r["fields"]; res = {"doc": doc, "split": split(doc), "category": a["category"], "difficulty": a["difficulty"],
                              "should_flag": exp.get("should_flag"), "review_required": r.get("review_required"),
                              "arith_warn": any("plus tax" in w or "add up" in w for w in r.get("warnings", []))}
    for ours, theirs in FIELDS.items():
        if theirs not in (exp.get("scored") or FIELDS.values()) and theirs != "vendor_name":
            pass
        e, g = exp.get(theirs), got.get(ours)
        if ours in ("total", "subtotal", "tax"):
            ok = num_eq(g, e) if e is not None else None
        elif ours == "supplier_name":
            ok = (norm(g)[:8] == norm(e)[:8]) if e else None
        else:
            ok = (norm(g) == norm(e)) if e else None
        res[ours] = {"ok": ok, "got": g, "exp": e}
    rows.append(res)
json.dump(rows, open(out, "w"), indent=1)

def summary(rs, label):
    line = [label.ljust(9), f"n={len(rs):3d}"]
    for f in FIELDS:
        sc = [r[f]["ok"] for r in rs if r[f]["ok"] is not None]
        line.append(f"{f[:8]}={100*sum(sc)/max(1,len(sc)):5.1f}%")
    rr = sum(1 for r in rs if r["review_required"]); line.append(f"review={rr}/{len(rs)}")
    print("  ".join(line))
for sp in ("dev", "holdout"):
    summary([r for r in rows if r["split"] == sp], sp)
summary(rows, "all")
if multi_rows:
    n = len(multi_rows); found = sum(m["found"] for m in multi_rows)
    print(f"multi-invoice files: {found}/{n} invoices returned; per field over all invoices:",
          "  ".join(f"{f[:8]}={sum(1 for m in multi_rows if m[f])}/{sum(1 for m in multi_rows if m[f] is not None)}"
                    for f in FIELDS))
