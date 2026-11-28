# Workflow change: LLM-assisted triage of CodeChecker findings

*Fill in the `[ ]` placeholders from `python triage.py eval`. Keep every percentage next to its count.*

## Summary
On a held-out set of [N] CodeChecker findings from [project], the assistant auto-labeled [coverage]% of them. When it dismissed a finding as a false positive it was right [FP precision]% of the time ([x]/[y]). It wrongly dismissed [missed] real bugs. Reviewer time fell from [before] to [after] ([saved_pct]%, [measured | estimated]).

## Before
1. CodeChecker runs in CI and produces [~N] findings per run.
2. A reviewer opens every finding in the CodeChecker UI, reads the code and the bug path, and decides.
3. Median time per finding: **[median_unassisted_s] s**. Most of it goes to findings that turn out to be noise (in our labels, [fp share]% are false positives).
4. Knowledge of "we always dismiss this pattern" lives in people's heads, and new reviewers relearn it.

## After
1. CodeChecker runs as before. `triage.py predict` labels each new finding using code context plus the team's own past labels.
2. The queue is sorted into three piles:
   - **Suggested FP** (high confidence): the reviewer skims the rationale and confirms. About [confirm s] s each.
   - **Suggested TP**: goes to the owner as a fix, with the rationale attached.
   - **Needs review** ([100−coverage]%): full manual review, same as before.
3. Every confirmed or overridden label is added to the history, so retrieval improves with use.
4. Guardrail: nothing is auto-suppressed. A person still confirms every dismissal. The tool reorders and pre-fills; it does not decide alone.

## Results ([N] test findings, [n_tp] TP / [n_fp] FP by human label)

| | Coverage | FP precision | FP recall | TP precision | TP recall | Missed real bugs |
|---|---|---|---|---|---|---|
| Dismiss everything | 100% | [ ] | [ ] | – | 0 | [n_tp] |
| Nearest past label | [ ] | [ ] | [ ] | [ ] | [ ] | [ ] |
| **LLM + retrieval** | [ ] | [ ] | [ ] | [ ] | [ ] | [ ] |

| Time | Before | After | Saved |
|---|---|---|---|
| Total for [N] findings | [before_s] s | [after_s] s | [saved_pct]% |

Inter-rater agreement on [30] double-labeled findings: κ = [ ].

## Where it fails
- [List the missed real bugs, each with its checker and why the model was wrong]
- [Checkers where the model mostly says needs_review]

## Decision
[Adopt / adopt for checkers X, Y only / don't adopt], because [one sentence tied to the missed-bug count and the time saved].

## Threats to validity
- One project with few true positives, so TP metrics have wide intervals.
- Labels come from [one / two] reviewers.
- After-time is [measured with a second reviewer / estimated with a fixed confirm time].
