# GPT transfer study on twelve configurations

Two conditions use the same AAS, system instruction, tool menu and simulated observations. L1 adds an asset ledger to the information available in L0. The fixed schedule assigns both conditions to each of 24 tasks across 12 configurations.

## Verify the published experiment without an API call

From this directory, with Python 3.12:

```sh
python -B launch.py check
```

This checks the original driver and five inputs against the recorded hashes, verifies the schedule, and reads the 48 episode rows. The published rows yield 47 sessions with an independent test and 43 correct terminal actions. The published episode, paired-task and execution tables are in `published/`.

## Run a fresh model comparison

1. Restore the main study's simulated observation fixtures as described in `../A2M_DI/RUN.md`. Keep `A2M_DI`, `A2M_DI_gpt12` and `diecast_twin` as siblings under `experiments/`.
2. Install the Python dependencies of the main study, including `requests` and `jsonschema`. The model transport uses the pinned snapshot `gpt-5-mini-2025-08-07` and requires an API account with access to that snapshot. Set `OPENAI_API_KEY` in your shell, or copy `.env.example` to `.env` beside this guide and fill it in.
3. Run the following commands. `prepare` issues a billed neutral request when no run protocol exists. `run` executes or resumes the 48 study sessions and writes new local responses and traces. The transport reuses a recorded response only if the request hash matches.

```sh
python -B launch.py prepare
python -B launch.py run --workers 4
python -B analysis_tools/verify_requests.py
python -B analysis_tools/check_transport.py
python -B analysis_tools/paired_analysis.py --require-complete
```

`launch.py` adapts credential lookup for different operating systems. It calls the byte-identical study driver in `run_gpt12.py`. `reference_protocol.json` is a public copy of the original protocol with the provider's transport response identifier omitted. A fresh run creates its own `protocol.json`. The model may give different answers on repetition. The cost estimate in the transport audit uses the prices recorded for the study.

## Execute proposed restarts in the simulated plant

Set `ISAAC_SIM_PYTHON` to the Isaac Sim 4.5 Python launcher. The execution harness copies the six simulator/dispatch modules from the main study and stages its registry and simulated scenes in `execution/simulation/`.

```sh
python -B execution/operate.py prepare
python -B execution/operate.py run
python -B execution/operate.py verify
```

The execution audit recomputes operating measurements over the scoring window for each requested restart. Original case-level results are in `published/execution/`. A fresh run writes separate files in `execution/`; the original API conversations and simulator logs are not distributed.
