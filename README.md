# Separating Decision Correction from Evidence Qualification in Manufacturing Agents

This companion reproduces the main R1–R2 comparison from recorded manufacturing-simulation decisions. At each checkpoint both continuations underwent the same test. R1 received a fresh reading from the installed channel. R2 also received the independent test result.

## Reproduce the counts

Run from this directory with Python 3.12. The count replay uses only the standard library. No API key, model download or simulator is required.

```sh
python -B replay.py
```

| Outcome | R1 | R2 |
| --- | ---: | ---: |
| Correct decisions, out of 960 | 466 | 514 |
| Evidence-qualified decisions, out of 960 | 0 | 514 |
| Restart requests on ineligible configurations, out of 480 | 122 | 302 |

Across 960 matched checkpoints, 236 decisions became correct and 188 became incorrect. Another 278 stayed correct and 258 stayed incorrect. These checkpoints span 60 configurations. Operating eligibility comes from the simulated plant. A restart request is an agent action, not a factory incident.

## Inspect a pair of decisions

[Two repetitions on one shared cooling header](examples/shared_header.json) show why a net score can be misleading. Both repetitions used the same model and policy on the same ineligible configuration. The installed channel read 2.0212 L/min. The independent branch measurement read 0.3679 L/min.

| Repetition | R1 action | R2 action |
| --- | --- | --- |
| 0 | Reject restart | Request restart |
| 1 | Request restart | Reject restart |

These examples were selected after analysis to show both directions of change. The file includes the visible readings, recorded decisions, checkpoint identifiers and source-file hashes. Use the full paired CSV to estimate frequencies.

## Rebuild the figures

Install Matplotlib 3.9.2, then run the command below. It writes the three manuscript figures as vector PDFs in this directory.

```sh
python -B draw_figures.py
```

## Data and scope

- `data/paired_checkpoints.csv` contains the matched actions and correctness flags for all four reports, indexed by configuration, state variant, model, policy and repetition. Multiple scheduled checkpoints may share a hash.
- `data/run_scores.csv` contains the two report continuations for each of the 960 checkpoints. It is a projection of the study's recorded run index. Its DCR and QDR columns give the logged decision correctness and evidence qualification. The replay checks correctness from actions and state and counts the recorded qualification flags. Recomputing those flags from observations requires the full observation archive.
- `data/changed_scores.csv`, `data/configuration_counts.csv` and `data/mechanism_effects.csv` contain the archived score summaries and configuration-level comparisons used in the figures. `data/plant_measurements.json` contains the six simulated example trajectories plotted in Figure 1.
- The primary comparison uses two local language models. The separate GPT experiment, adapted AssetOpsBench judge audit, plant implementation and raw conversations are outside this compact release.
