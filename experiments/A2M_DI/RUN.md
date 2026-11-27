# Manufacturing restart experiments

Run these commands from `experiments/A2M_DI`. This directory contains the study implementation for the three simulated mechanisms, the local model and baseline policies, report interventions, scoring, end-of-line recordings and AssetOpsBench evaluations. The `experiments/diecast_twin` sibling supplies the original MCP client and external-record parser. The GPT extension is in the adjacent `A2M_DI_gpt12` directory. The repository root contains the final figure scripts and the offline numerical replay.

## Start with recorded sensor data

Use Python 3.12 for analysis and the NVIDIA standalone Isaac Sim 4.5.0 Python launcher for physical acquisition. The original model servers ran on Windows using llama.cpp b12722. Install the analysis packages in a separate Python environment.

```sh
python -m pip install -r requirements-analysis.txt
python -B prepare_inputs.py
python -B tools/plan.py --check
python -B -m a2m_reval plan-rescue --profile main --dry-run
python -B finite/native_study.py freeze
python -B finite/native_study.py pilot
```

Restoration checks the SHA-256 of a bundle of 4,464 actor-visible simulator packets and expands them under `physics/observations`. This includes the first packet for all 768 development, pilot and main tasks and the additional measured histories acquired in the original study. The MCP process exposes observations only when the corresponding tool is called. The pilot command uses the released records to run eight classical procedures on 96 tasks, writes 768 policy records and enqueues simulated operating intents. Issuing an intent and executing it are separate steps.

The original stage locks, split assignments, model snapshots and code digests are in `configs/study.json`, `registry/` and `protocols/`. Model-facing records are separate from evaluator-only simulation outcomes under `physics/private`. The 24 detached counterfactual traces, their operating labels and 16 flow scenes in that directory also support the 12-configuration GPT extension. Generation of other physical histories and original-scale operating receipts requires the simulator. The public packet bundle contains the prefix histories actually acquired. A new actor can request a different history.

## Acquire a fresh simulated plant

F1 and F2 solve the study's lumped hydraulic equations using the sensor connections read from authored USD. F3 runs a guided rigid-body fixture in PhysX. Each renderer and physical worker in `physics/` reads local simulated inputs. The example below uses PowerShell. Set `$isaacPython` to the standalone `python.bat` in your own Isaac Sim 4.5 installation.

```powershell
& $isaacPython physics/hydraulic_capture.py --splits pilot --hz 240 --prefix 0 1
& $isaacPython physics/isaac_capture.py --split pilot --hz 240 --prefix 0 1
python -B physics/verify_physics.py --splits pilot --hz 240 --prefix 0
python -B physics/verify_physics.py --splits pilot --hz 240 --prefix 1
python -B physics/independent_audit.py --split pilot --prefix 1
```

Use a fresh working copy for new acquisitions so that new hardware results and archived input records retain separate provenance. For a contact-engine smoke test, use `physics/isaac_capture.py --split dev --count 1 --hz 240 --prefix 0 --forks counterfactual`. Use full split counts for the audited runs. The main cohort uses `id` and `ood`. The solver sensitivity check uses development units at 120, 240 and 480 Hz. Generate a prefix with the same command pair and verify it before scoring that history. The diagnostic budget is eight probes. `physics/watch_requested_histories.py`, `physics/reacquire_flow_prefixes.py` and `physics/demand_contact_service.py` handle deeper histories selected during acquisition.

## Generate and score local-model decisions

```powershell
python -B tools/local_models.py
python -B tools/serve_local.py qwen --slots 4
python -B tools/serve_local.py granite --slots 4
python -B tools/run_experiments.py pilot --workers 3
python -B tools/run_experiments.py pilot_rescue --workers 3
python -B tools/run_experiments.py main --workers 3
python -B tools/run_experiments.py main_rescue --workers 3
```

The installer downloads the original pinned GGUF files and the Windows llama.cpp executable and checks their hashes. The inference endpoints run on loopback. The `pilot` and `main` phases run the autonomous policies. The `*_rescue` phases branch at the saved checkpoint. Generated text can differ with a new GPU, driver or batch. Once intents exist, drain them with `python -B physics/serve_intents.py --isaac-python "$isaacPython"`. This worker handles F1/F2 with the CPU integrator and starts Isaac Sim for F3. Check receipts and complete any outstanding physical runs before producing execution scores.

```sh
python -B tools/score_live.py main
python -B tools/score_live.py main_rescue
python -B tools/arm_analysis.py main main_rescue
python -B finite/check_live_primary.py main main_rescue --require-execution
python -B finite/disclosures.py
```

The original study scheduled 5,760 main autonomous runs and 7,680 report continuations. Fresh acquisition writes model responses, command receipts and postcondition trajectories to the working copy. The source release distributes the recorded primary comparison and a subset of physical fixtures. The entire raw acquisition archive and prior-study conversations are not bundled.

## External measurements and judge experiments

For the measurements from real equipment, `data/eol_holdout.py` downloads Mendeley Data v2, constructs the acquisition-level holdout and verifies file provenance. Follow the upstream dataset terms. The original split excludes acquisitions identified in the earlier study manifest in the sibling `diecast_twin` directory.

The original public v2 metadata snapshot is included in `data/sources/eol-v2-snapshot.json`. It identifies the contributors, dataset version and CC BY 4.0 license of [Pneumatic Pressure and Electrical Current Time Series in Manufacturing](https://doi.org/10.17632/ypzswhhzh9.2). The fetch command uses this snapshot and obtains the ZIP and file inventory from Mendeley. The build checks the 468 CSVs against the inventory.

```sh
python -B data/eol_holdout.py fetch
python -B data/eol_holdout.py build
python -B data/eol_holdout.py verify
python -B data/run_eol_agents.py freeze
python -B data/run_eol_agents.py run --engine qwen --jobs 2
python -B data/run_eol_agents.py run --engine granite --jobs 2
python -B data/run_eol_agents.py score
```

For the accompanying forced-observation check, run `data/eol_forced_observations.py run --engine qwen`, repeat with `granite`, then run its `score` command.

For the judge study, obtain [IBM AssetOpsBench](https://github.com/IBM/AssetOpsBench/tree/075bd1aed039cdc54ae99091cc0b551e42b294a8) at commit `075bd1aed039cdc54ae99091cc0b551e42b294a8` and run `uv sync --frozen` from that checkout. `prepare_inputs.py --ibm-scenarios` fetches and verifies the separately pinned original scenario index. The public benchmark example can be checked directly with the IBM checkout. Use the IBM environment's Python for scripts that import its evaluator.

```sh
python -B data/check_aob_end_time.py <IBM-checkout>
python -B data/export_main_aob.py
python -B data/main_judges.py freeze
python -B data/main_judges.py run --checkout <IBM-checkout> --route qwen
python -B data/main_judges.py run --checkout <IBM-checkout> --route granite
python -B data/main_judges.py run --checkout <IBM-checkout> --route phi
python -B data/main_judges.py summarize
python -B data/main_judge_analysis.py analyze
python -B data/public_claim_conflicts.py
```

The adapted judge consumes newly generated main trajectories. Run `tools/local_judge.py install`, `serve` and `smoke` to prepare its dedicated local route; model assignments and ports are in `data/aob/main_judge_protocol.json`. Historical controls that explicitly audit the previous 288 sessions expect those original conversations or their upstream project rerun. Additional controls for tool choice, model size and observation-path changes are implemented in `tools/tool_choice_control.py`, `tools/scale_control.py` and `finite/stress/`. Historical delivery and manuscript-build utilities are included as source and refer to materials from the study workspace.
