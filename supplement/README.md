# Evidence and replay guide

Commands below assume a working directory of `supplement` in this repository. The top-level command `python -B verify_all.py` runs checks in a temporary copy from the parent directory. Python 3.12 was used with the versions listed in `requirements-verification.txt`. No new model calls are needed. Avoid optimized Python mode because the checks use assertions.

## Original experiment and retrospective analyses

| Paper result | Records and checks |
| --- | --- |
| Simulated operating labels | [Figure data and original trajectories](../FIGURES.md) describe the pressure, flow and guide-position records. The labels derive from simulated operating trials. |
| Protocol sequence | [Schedules](schedules) and [timeline](schedules/timeline) provide four manifests, attempt logs, pilot outcome extracts and the pinned analysis program. File times are internal provenance. The original attempt logs include retries. |
| Planned accuracy contrasts | [Paired checkpoints](../data/paired_checkpoints.csv) cover 960 schedules from 60 configurations and 913 prefix hashes. R0 through R3 start from a common history for each schedule. [Worked reports](schedules/worked_reports.json) give a full example. |
| Autonomous decisions, costs and response bias | [Reanalysis](reanalysis/README.md) checks 5,760 autonomous episodes and 3,840 report continuations on V2/V3, including operating receipts. Handoffs receive no decisive accuracy credit and are reported separately. |
| Earlier model and judge checks | [Outcome extracts](outcomes/README.md) supply historical GPT-5 mini and judge assignments. The 14B pilot is in schedules. The original 24-history repeat control used a different offload setting. |

~~~sh
python -B schedules/timeline/verify.py
python -B schedules/replay_review.py ../data/paired_checkpoints.csv
python -B ../paired_audit.py
python -B reanalysis/decision_audit.py --output audit_results
python -B outcomes/replay_outcomes.py
~~~

## Exploratory follow-ups

The two original accuracy contrasts use 97.5% intervals. Exploratory intervals use 95%. For the local models, the bootstrap preserves both states and all scheduled repeats within a configuration, stratifying by equipment family and structural split. The hosted comparison is descriptive. The follow-ups use the same simulated configurations and operating references as the original study.

| Directory | Scope |
| --- | --- |
| [local](local/README.md) | Two new seeds on the same histories under R1, R2 and edited R2. The additional prompt check removes two finality instructions on a twelve-configuration subset. |
| [scale14](scale14/README.md) | New 14B autonomous histories and R1/R2 continuations across all 60 configurations. Pilot outcomes are excluded. |
| [gpt](gpt/README.md) | A separate GPT-5.4 mini report experiment on the twelve original hosted configurations. The GPT-5 mini endpoint had retired. |
| [citations](citations/README.md) | Retrospective comparison of record identifiers in the original R2 answers and the corresponding test reports. |

~~~sh
python -B citations/audit_citations.py
python -B local/analyze.py
python -B local/prompt/terminal_wording.py replay
python -B local/prompt/interaction.py
python -B local/prompt/check_pooled.py
python -B scale14/audit_scale14.py
python -B gpt/gpt_reports.py replay
python -B gpt/check_pairs.py
~~~

## Independent public-data checks

[IBM files](ibm/README.md) reproduce the only interval reference in the three bundled CouchDB demonstrations at the pinned commit. The rescoring uses the original static scorer and the same procedural answer with two versions of one timestamp. [Factory windows](outcomes/README.md) come from a published electric-drive test station, Mendeley Data version 2, DOI 10.17632/ypzswhhzh9.2. The factory task checks record selection. Neither public source supplies restart permissions or field consequences.

~~~sh
python -B ibm/audit_ibm_intervals.py
python -B ibm/rescore_reference.py
python -B outcomes/replay_outcomes.py
~~~

Offline replay verifies the recorded observations and analyses. New plant simulations, model generation and re-extraction from the full original archive require the original dependencies and data. Each directory describes what is available. No credentials or model weights are included.
