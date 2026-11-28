"""Offline checks (no API): split, retrieval, metrics. Run: python test_triage.py"""
import tempfile
from pathlib import Path
import triage

src = tempfile.mkdtemp()
Path(src, "a.c").write_text("int f(char *p) {\n  if (!p) return 0;\n  return *p;\n}\n" * 3)


def finding(h, checker, msg, line=3):
    return {"report_hash": h, "checker_name": checker, "message": msg, "line": line, "column": 1,
            "severity": "HIGH", "analyzer_name": "clangsa", "file": {"path": "a.c"}, "bug_path_events": []}


# split is deterministic and roughly the requested fraction
hs = [f"h{i}" for i in range(2000)]
assert [triage.is_test(h, 0.3) for h in hs] == [triage.is_test(h, 0.3) for h in hs]
assert 0.25 < sum(triage.is_test(h, 0.3) for h in hs) / 2000 < 0.35

# retrieval puts the same-checker finding first
hist = [(finding("1", "core.NullDereference", "null deref of p"), "fp"),
        (finding("2", "bugprone-narrowing-conversions", "narrowing conversion from long to int"), "tp")]
top = triage.Retriever(hist, src).top(finding("3", "core.NullDereference", "dereference of null pointer"))
assert top[0][0][0]["report_hash"] == "1", top

# render includes the marked line and survives a missing file
assert ">>    3" in triage.render(finding("x", "c", "m"), src)
assert "source not found" in triage.render({**finding("x", "c", "m"), "file": {"path": "nope.c"}}, src)

# metrics: 4 test findings, one needs_review, one real bug wrongly dismissed
labels = {h: {"label": l, "seconds": "60"} for h, l in [("a", "fp"), ("b", "fp"), ("c", "tp"), ("d", "tp")]}
preds = {"a": {"label": "fp", "knn_label": "fp"}, "b": {"label": "needs_review", "knn_label": "fp"},
         "c": {"label": "tp", "knn_label": "fp"}, "d": {"label": "fp", "knn_label": ""}}
m = triage.metrics(labels, preds, {}, confirm_seconds=15)
assert m["llm"]["coverage"] == 0.75 and m["llm"]["missed_real_bugs"] == 1
assert m["llm"]["fp"] == {"precision": 0.5, "recall": 0.5, "f1": 0.5}, m["llm"]["fp"]
assert m["time"]["before_s"] == 240 and m["time"]["after_s"] == 15 * 3 + 60
assert m["knn_baseline"]["coverage"] == 0.75
print("ok")
