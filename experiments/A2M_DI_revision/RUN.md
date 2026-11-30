# Post-experiment audits

The scripts in this directory join model actions to observations, operating records and the six fields of an adapted AssetOpsBench judge. The original analyses used Python 3.12, NumPy 1.26.4 and jsonschema 4.23.0. Run the following commands from this directory.

## Inspect the published judge disagreement

```sh
python -B evidence/mechanisms/replay_excerpt.py
```

This standard-library check validates the IDs of the recorded measurements and applies the published commissioning model to their units and values. In the selected case the evidence supported rejection, the agent requested a restart and the local adapted judge passed it. The excerpt and `judge_join.csv` contain study-generated simulated results. The excerpt omits the full prompt, replies and transport metadata.

## Rerun the cohort-level audits

After generating the original study's model responses, tool-choice controls, judging records, dispatch receipts and score tables under `../A2M_DI`, run:

```sh
python -B evidence/actors/audit.py --archive ../A2M_DI --out replay/actors
python -B evidence/mechanisms/audit_mechanisms.py --original ../A2M_DI --out replay/mechanisms
```

The actor audit validates the saved choices and confidence intervals. The mechanism audit joins pre-command observations to outcomes and rebuilds the worked judge case. Both scripts contain assertions against the reported run, so independent model draws can produce different counts and fail a historical equality check. `evidence/actors/model_templates.py` inspects externally obtained GGUF weights.

`make_run_index.py` and `build_packet.py` under `evidence/provenance` construct the historical reviewer packet. The byte-for-byte archive checks in `verify_review.py`, `evidence/actors/verify_release.py` and `evidence/mechanisms/check_release_inputs.py` require the original raw ZIP(s), inventories and completion ledgers. Those historical packet files are separate from this public source distribution. `paper/figures/make_forks.py` renders an earlier draft of the fork diagram. The published figure renderer is `../../draw_figures.py`.
