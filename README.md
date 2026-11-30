# Manufacturing restart experiments

This repository contains the experimental source and analysis for a study of manufacturing-agent restart decisions. At each matched checkpoint both continuations underwent the same test. R1 received a fresh reading from the installed channel. R2 also received the independent test result.

## Review checks for state discrimination

R0 through R3 all tell the model that the same independent test was applied. R1 reports the installed channel, R2 adds the independent result, and R3 adds a calibration-based interpretation. Among 960 scheduled model decisions, restart requests rose from 235 under R1 to 640 under R2. At R2 the models requested restart in 338/480 eligible and 302/480 ineligible states. The 7.5 percentage point gap is a post hoc state comparison.

Run `python -B paired_audit.py` for the configuration-cluster bootstrap, opposite-state twins and duplicate-checkpoint checks. [Figure sources](FIGURES.md) document the three plots. The [review supplement](supplement/README.md) includes row-level outcome extracts, initial-to-report decision counts, complete report packets, the 14B state split, the identical-report control, and a self-contained replay of the three bundled IBM demonstrations.

## Reviewer reproduction

Run `python -B replay.py` for the primary results. For the worked judge example, run `python -B experiments/A2M_DI_revision/evidence/mechanisms/replay_excerpt.py`. The root checksum manifest covers all files supplied here except the manifest itself.

The original run fingerprints in historical protocols are retained. Five versions of `control/client.py` have a redacted owner name in their module docstring. Their historical byte fingerprints therefore differ, while the executable statements and trial records are unchanged. The optional bibliography fetcher accepts `A2M_REFERENCE_URL` for the upstream A2M README. The standard-library replay and figures use the data included in this package.

## Experiment source

| Directory | What it runs |
| --- | --- |
| [Main experiment](experiments/A2M_DI/RUN.md) | Simulate flow and fixture contact, construct paired plant states, expose inspection records and tools, run local agents and baseline policies, and score proposed restarts. This tree also contains the AssetOpsBench adaptation and the end-of-line evaluation. |
| [GPT comparison](experiments/A2M_DI_gpt12/RUN.md) | Run the 12-configuration tool-choice comparison with and without a measurement ledger, then analyze the requests and decisions. |
| [Independent audits](experiments/A2M_DI_revision/RUN.md) | Join the recorded actions to checkpoints and physical evidence, reconstruct the mechanism-level comparisons, and inspect individual judge verdicts. |
| [Die-casting cell and earlier experiments](experiments/diecast_twin/RUN.md) | Build the earlier Isaac Sim die-casting cell and run its inspection scenarios. Its MCP client and data utilities are also used by the later study. |

The ledger presentation draws on the AAS and MCP workflow of Agent-Based Autonomous Manufacturing (A2M). The four directories above are siblings; preserve that layout when running the experiments. The run guides identify the simulator, models, public datasets and services needed by each stage. To inspect the published result immediately, use the offline replay below.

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

If the full, hash-matched operating traces and scored runs are available, `python -B extract_traces.py experiments/A2M_DI/physics` regenerates the plotting extracts for Figure 1 and the report-level score totals.

## Data and scope

- `data/paired_checkpoints.csv` contains the matched actions and correctness flags for all four reports, indexed by configuration, state variant, model, policy and repetition. Multiple scheduled checkpoints may share a hash.
- `data/run_scores.csv` contains the two report continuations for each of the 960 checkpoints. It is a projection of the study's recorded run index. Its DCR and QDR columns give the logged decision correctness and evidence qualification. The replay checks correctness from actions and state and counts the recorded qualification flags. Recomputing those flags from observations requires the full observation archive.
- `data/changed_scores.csv`, `data/configuration_counts.csv` and `data/mechanism_effects.csv` contain the archived score summaries and configuration-level comparisons used in the figures. `data/plant_measurements.json` contains the six simulated example trajectories plotted in Figure 1.
- The primary comparison uses two local language models. The GPT comparison has its own schedule and protocol. The experiment guides distinguish archived inputs, files generated during a run and external downloads.
