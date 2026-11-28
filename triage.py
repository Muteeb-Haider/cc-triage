"""LLM-assisted triage for CodeChecker findings.

  python triage.py label   FINDINGS --src DIR            # human ground truth + baseline timing
  python triage.py predict FINDINGS --src DIR            # retrieve similar + ask Claude, on the held-out split
  python triage.py review  FINDINGS --src DIR            # timed assisted review of the held-out split
  python triage.py eval                                  # precision/recall/coverage/time saved

FINDINGS is the output of `CodeChecker parse <reports> -e json -o findings.json`.
"""
import argparse, csv, hashlib, json, statistics, sys, time
from pathlib import Path
from typing import Literal

LABELS_CSV, PRED_CSV, REVIEW_CSV = "labels.csv", "predictions.csv", "review.csv"
HUMAN = {"t": "tp", "f": "fp", "u": "unsure"}


# ---------- data ----------
def load_findings(path):
    seen, out = set(), []
    for r in json.load(open(path, encoding="utf-8"))["reports"]:
        if r["report_hash"] not in seen:  # same location reached from several TUs
            seen.add(r["report_hash"])
            out.append(r)
    return out


def read_csv(path):
    p = Path(path)
    return {row["report_hash"]: row for row in csv.DictReader(open(p, encoding="utf-8"))} if p.exists() else {}


def append_csv(path, row):
    new = not Path(path).exists()
    with open(path, "a", newline="", encoding="utf-8") as f:  # one row per write: a crash loses nothing
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def is_test(h, frac):
    """Deterministic held-out split by report hash, so reruns and teammates get the same split."""
    return int(hashlib.sha256(h.encode()).hexdigest(), 16) % 1000 < frac * 1000


def snippet(src, rel, line, radius):
    try:
        lines = (Path(src) / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return f"<source not found: {rel}>"
    lo, hi = max(1, line - radius), min(len(lines), line + radius)
    return "\n".join(f"{'>>' if i == line else '  '}{i:5d} {lines[i - 1]}" for i in range(lo, hi + 1))


def render(r, src, radius=12):
    """Everything a reviewer (human or model) sees for one finding."""
    parts = [f"[{r['analyzer_name']}] {r['checker_name']}  severity={r['severity']}",
             f"{r['file']['path']}:{r['line']}:{r['column']}: {r['message']}", "",
             snippet(src, r["file"]["path"], r["line"], radius)]
    events = [e for e in r.get("bug_path_events", [])
              if (e["file"]["path"], e["line"]) != (r["file"]["path"], r["line"])]
    if events:
        parts += ["", "Bug path:"]
        for e in events[-8:]:  # ponytail: last 8 steps only; long clangsa paths are mostly setup
            parts.append(f"  {e['file']['path']}:{e['line']}: {e['message']}")
        for e in events[-3:]:
            parts += [f"-- {e['file']['path']}:{e['line']}", snippet(src, e["file"]["path"], e["line"], 2)]
    return "\n".join(parts)


# ---------- retrieval ----------
class Retriever:
    """TF-IDF over checker + message + code around the line. Same checker is what matters most,
    so the checker name is repeated to dominate the vector."""

    def __init__(self, history, src):
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.history, self.src = history, src
        self.vec = TfidfVectorizer(token_pattern=r"[A-Za-z_][A-Za-z0-9_.\-]+", sublinear_tf=True)
        self.m = self.vec.fit_transform([self._doc(r) for r, _ in history]) if history else None

    def _doc(self, r):
        return " ".join([r["checker_name"]] * 5 + [r["message"], snippet(self.src, r["file"]["path"], r["line"], 3)])

    def top(self, r, k=5):
        if self.m is None:
            return []
        sims = (self.m @ self.vec.transform([self._doc(r)]).T).toarray().ravel()
        return [(self.history[i], float(sims[i])) for i in sims.argsort()[::-1][:k] if sims[i] > 0]


# ---------- model ----------
SYSTEM = """You triage static-analysis findings from CodeChecker (Clang Static Analyzer, clang-tidy, cppcheck) for a C codebase.
Decide whether a finding is a true positive (a real defect or a violation the team would fix) or a false positive (the analyzer is wrong, or the pattern is intentional and safe here).
Use the code context, the bug path, and the labeled past findings. Past labels show this team's conventions: if they consistently dismiss a checker pattern, follow that unless this instance is materially different.
Answer needs_review when the visible context is not enough to decide (for example, the decision depends on code you cannot see) or when evidence is mixed. A wrong confident answer costs more than needs_review: a dismissed real bug is the worst outcome.
Rationale: one or two sentences citing the specific code or past finding that decided it."""


def ask_claude(client, r, neighbors, src):
    from pydantic import BaseModel

    class Triage(BaseModel):
        label: Literal["tp", "fp", "needs_review"]
        confidence: Literal["high", "medium", "low"]
        rationale: str

    past = "\n\n".join(f"### Past finding (similarity {s:.2f}) labeled {lab.upper()}\n{render(h, src, 4)}"
                       for (h, lab), s in neighbors) or "(no similar labeled findings)"
    prompt = f"<past_findings>\n{past}\n</past_findings>\n\n<finding>\n{render(r, src)}\n</finding>"
    resp = client.beta.messages.parse(
        model="claude-opus-5-5",
        max_tokens=4000,
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_format=Triage,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return "needs_review", "low", f"model declined ({resp.stop_reason})"
    t = resp.parsed_output
    return t.label, t.confidence, t.rationale


# ---------- commands ----------
def cmd_label(a):
    done = read_csv(LABELS_CSV)
    todo = [r for r in load_findings(a.findings) if r["report_hash"] not in done]
    print(f"{len(done)} labeled, {len(todo)} to go. Keys: t=true positive, f=false positive, u=unsure, q=quit")
    for i, r in enumerate(todo, 1):
        print("\n" + "=" * 100 + f"\n#{i}/{len(todo)}\n" + render(r, a.src))
        t0 = time.monotonic()
        while (k := input("label [t/f/u/q]> ").strip().lower()) not in (*HUMAN, "q"):
            pass
        if k == "q":
            return
        secs = round(time.monotonic() - t0, 1)
        note = input("note (optional)> ").strip()
        append_csv(LABELS_CSV, {"report_hash": r["report_hash"], "checker": r["checker_name"],
                                "file": r["file"]["path"], "line": r["line"], "label": HUMAN[k],
                                "seconds": secs, "note": note})


def cmd_predict(a):
    import anthropic

    labels, done = read_csv(LABELS_CSV), read_csv(PRED_CSV)
    findings = [r for r in load_findings(a.findings) if labels.get(r["report_hash"], {}).get("label") in ("tp", "fp")]
    history = [(r, labels[r["report_hash"]]["label"]) for r in findings if not is_test(r["report_hash"], a.test_frac)]
    test = [r for r in findings if is_test(r["report_hash"], a.test_frac) and r["report_hash"] not in done]
    print(f"history={len(history)} test_remaining={len(test)}")
    ret, client = Retriever(history, a.src), anthropic.Anthropic()
    for i, r in enumerate(test, 1):
        nb = ret.top(r, a.k)
        t0 = time.monotonic()
        try:
            label, conf, why = ask_claude(client, r, nb, a.src)
        except anthropic.APIStatusError as e:
            print(f"  API error {e.status_code} on {r['report_hash']}, skipping (rerun resumes)", file=sys.stderr)
            continue
        append_csv(PRED_CSV, {"report_hash": r["report_hash"], "checker": r["checker_name"], "label": label,
                              "confidence": conf, "rationale": why,
                              "knn_label": nb[0][0][1] if nb else "", "llm_seconds": round(time.monotonic() - t0, 1)})
        print(f"[{i}/{len(test)}] {r['checker_name']}: {label} ({conf})")


def cmd_review(a):
    preds, done = read_csv(PRED_CSV), read_csv(REVIEW_CSV)
    todo = [r for r in load_findings(a.findings) if r["report_hash"] in preds and r["report_hash"] not in done]
    print("Keys: enter=accept suggestion, t/f=override, q=quit")
    for i, r in enumerate(todo, 1):
        p = preds[r["report_hash"]]
        print("\n" + "=" * 100 + f"\n#{i}/{len(todo)}\n" + render(r, a.src))
        print(f"\nSUGGESTION: {p['label'].upper()} ({p['confidence']}) - {p['rationale']}")
        t0 = time.monotonic()
        while (k := input("[enter/t/f/q]> ").strip().lower()) not in ("", "t", "f", "q"):
            pass
        if k == "q":
            return
        if k == "" and p["label"] == "needs_review":
            k = input("needs_review - your call [t/f]> ").strip().lower()
            while k not in ("t", "f"):
                k = input("[t/f]> ").strip().lower()
        final = HUMAN.get(k, p["label"])
        append_csv(REVIEW_CSV, {"report_hash": r["report_hash"], "final": final,
                                "accepted": final == p["label"], "seconds": round(time.monotonic() - t0, 1)})


def metrics(labels, preds, review, confirm_seconds):
    """Pure function over the three CSVs so it can be tested without the API."""
    from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

    rows = [(labels[h]["label"], p) for h, p in preds.items() if labels.get(h, {}).get("label") in ("tp", "fp")]
    y = [t for t, _ in rows]
    out = {"n_test": len(rows), "truth_counts": {c: y.count(c) for c in ("tp", "fp")}}

    def score(pred):
        auto = [(t, q) for t, q in zip(y, pred) if q != "needs_review"]
        res = {"coverage": len(auto) / len(y) if y else 0,
               "auto_accuracy": sum(t == q for t, q in auto) / len(auto) if auto else 0,
               "missed_real_bugs": sum(t == "tp" and q == "fp" for t, q in zip(y, pred)),
               "confusion(rows=truth tp,fp; cols=pred tp,fp,needs_review)":
                   confusion_matrix(y, pred, labels=["tp", "fp", "needs_review"])[:2].tolist()}
        # needs_review counts as "not predicted" for recall: it was not auto-resolved
        p, r, f, _ = precision_recall_fscore_support(y, pred, labels=["tp", "fp"], zero_division=0)
        for i, c in enumerate(("tp", "fp")):
            res[c] = {"precision": round(p[i], 3), "recall": round(r[i], 3), "f1": round(f[i], 3)}
        return res

    out["llm"] = score([p["label"] for _, p in rows])
    out["knn_baseline"] = score([p["knn_label"] or "needs_review" for _, p in rows])
    out["all_fp_baseline"] = score(["fp"] * len(rows))

    # Time: before = measured unassisted seconds for these same findings.
    test_h = [h for h in preds if labels.get(h, {}).get("label") in ("tp", "fp")]
    before = sum(float(labels[h]["seconds"]) for h in test_h)
    if review:
        after = sum(float(review[h]["seconds"]) for h in test_h if h in review)
        before_cmp = sum(float(labels[h]["seconds"]) for h in test_h if h in review)
        out["time"] = {"source": "measured (review.csv)", "findings": sum(h in review for h in test_h),
                       "before_s": round(before_cmp), "after_s": round(after),
                       "acceptance_rate": round(sum(review[h]["accepted"] == "True" for h in test_h if h in review)
                                                / max(1, sum(h in review for h in test_h)), 3)}
    else:  # ponytail: estimate; replace with review.csv from a second reviewer for a real number
        after = sum(confirm_seconds if preds[h]["label"] != "needs_review" else float(labels[h]["seconds"])
                    for h in test_h)
        out["time"] = {"source": f"estimated (confirm={confirm_seconds}s, needs_review=full baseline)",
                       "findings": len(test_h), "before_s": round(before), "after_s": round(after)}
    t = out["time"]
    t["saved_pct"] = round(100 * (1 - t["after_s"] / t["before_s"]), 1) if t["before_s"] else 0
    t["median_unassisted_s"] = statistics.median(float(l["seconds"]) for l in labels.values()) if labels else 0
    return out


def cmd_eval(a):
    print(json.dumps(metrics(read_csv(LABELS_CSV), read_csv(PRED_CSV), read_csv(REVIEW_CSV), a.confirm_seconds),
                     indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("label", "predict", "review"):
        s = sub.add_parser(name)
        s.add_argument("findings")
        s.add_argument("--src", required=True, help="source root that report paths are relative to")
        s.add_argument("--test-frac", type=float, default=0.3)
        s.add_argument("-k", type=int, default=5, help="similar past findings to show the model")
    sub.add_parser("eval").add_argument("--confirm-seconds", type=float, default=15)
    a = ap.parse_args()
    {"label": cmd_label, "predict": cmd_predict, "review": cmd_review, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
