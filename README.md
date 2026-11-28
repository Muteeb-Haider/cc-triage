# CodeChecker triage assistant

For each CodeChecker finding: retrieve the most similar **already-labeled** findings (TF-IDF on checker + message + code), show Claude the finding, its code context, its bug path and those neighbors, and get back `tp` / `fp` / `needs_review` with a confidence and a one-line rationale.

Dataset: Lua 5.4.7 analyzed with clangsa + clang-tidy + cppcheck (`sensitive` profile) gives **142 unique findings** (`data/findings.json`). Rebuild it with `bash analyze.sh` in WSL.

## Run

```bash
pip install anthropic scikit-learn
export ANTHROPIC_API_KEY=sk-ant-...

python triage.py label   data/findings.json --src data/lua   # 1. you label every finding (timed)
python triage.py predict data/findings.json --src data/lua   # 2. model labels the held-out 30%
python triage.py review  data/findings.json --src data/lua   # 3. optional: timed assisted review
python triage.py eval                                       # 4. metrics as JSON
python test_triage.py                                       # offline self-check
```

Every command resumes where it stopped. Rows are appended one at a time to `labels.csv`, `predictions.csv` and `review.csv`.

## Evaluation plan

**Ground truth.** A person labels all 142 findings unassisted, with `label`:
- `t`: a real defect, or a violation the team would fix.
- `f`: the analyzer is wrong, or the pattern is intentional and safe here.
- `u`: unsure. These are excluded from scoring and their count is reported.

Write the decision rule down before you start. For example: "clang-tidy style checks with no behavioral effect are `f`". Apply it the same way to every finding. For credibility, have a second person label a random 30 and report agreement (Cohen's kappa). If it's below about 0.6, the labels are the problem, not the model.

**Split.** A fixed 70/30 split by hash of `report_hash` (`is_test`). The 70% is the "past findings" memory that retrieval searches. The 30% is the test set and is never retrieved from. Findings are deduplicated by `report_hash`, so the same header line reached from different translation units can't leak across the split.

**Metrics** (`eval`), computed on the test set:

| Metric | Why it matters |
|---|---|
| **Coverage**: share of findings auto-labeled (not `needs_review`) | How much of the queue the tool takes off people |
| **FP precision** | When the tool says "dismiss", how often it's right. This is the number that makes reviewers trust it |
| **FP recall** | Share of all real false positives it resolved. `needs_review` counts as a miss |
| **Missed real bugs**: TP predicted as FP | The cost that matters. Report it as a count, not just a rate |
| TP precision/recall | Reported, but expect very few TPs in Lua (see the limits below) |

**Baselines** on the same test set:
- `all_fp_baseline`: dismiss everything. This is the bar to beat when FPs dominate. High accuracy alone means nothing.
- `knn_baseline`: copy the label of the nearest past finding. If the LLM doesn't beat this, retrieval is doing the work and the API cost isn't justified.

**Time saved.**
- *Before*: the measured seconds per finding from unassisted labeling.
- *After* (preferred): measured seconds in `review` mode. Use a **second reviewer** who hasn't labeled these findings, otherwise memory makes the after-times too short.
- *After* (fallback, reported as an estimate): `--confirm-seconds` (default 15) for each auto-labeled finding, plus the full baseline time for each `needs_review`.
- Report `saved_pct`, together with the missed-bug count. Time saved by missing bugs isn't a saving.

**Known limits.**
- Lua is mature code, so expect roughly 90% false positives and a handful of true positives. TP metrics will have wide error bars.
- To test bug-finding, add a second, less polished C project to `analyze.sh`. `load_findings` takes any CodeChecker JSON, and labels are keyed by hash, so the files can be concatenated.
- n=35 test findings (before dropping `unsure`) is enough for a pilot, not a claim. State the counts next to every percentage.
