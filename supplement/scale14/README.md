# Qwen2.5-14B follow-up

This exploratory extension covers the original 60 simulated configurations. For each configuration it crosses V2 (eligible) and V3 (ineligible), base records (L0) and a ledger (L1), and two fresh replicate indices. The 480 schedules each begin with an autonomous session and have two terminal continuations. R1 includes the installed reading and a test notice. R2 adds the independently measured response. These are recommendations scored against the original simulated operational labels. The extension supplies no new plant measurements.

The earlier 12-configuration subset is included with new seeds. Its original outcomes are excluded from the new totals. The weights are the three original Q4_K_M shards, verified against the hashes in `protocol.json`. The follow-up used two llama.cpp slots with 4,096 tokens per slot. The earlier run used three slots with 8,192 tokens per slot. The new seed schedule, runtime concurrency and potential changes in the generated history preclude treating a pair of generations from different runs as the same model decision.

## Replay

Run `python -B audit_scale14.py` with Python 3.12 and NumPy. The script verifies the frozen schedule digest, paired seeds and dialogue histories, test disclosure, response IDs, recorded actions and all reported summaries. It resamples whole configurations within the six mechanism-by-split strata for the exploratory 95% intervals. Each draw keeps the two states, both presentations and both replicates together.

- `jobs.json` lists all 480 schedules, including the overlap with the earlier sample.
- `records.jsonl.gz` contains the exact submitted payloads, generated answer text, request digests, response identifiers, timestamps and token counts. The nested sequences distinguish autonomous calls from the paired continuations.
- `actions.csv` lists one row per schedule, including the expected action, model actions, probe count, seeds and SHA-256 request digests.
- `summary.json` reports outcomes for the complete sample, the two presentations, the earlier 12 configurations with fresh draws and the other 48 configurations. Intervals describe variation across the simulated configurations.

## Fresh generations

For fresh model calls, use the full study environment with the original simulation archive, including its registry, prior 14B schedule, MCP tools, public observations, raw trajectories and broker audits. The archive must have the directory structure of the original A2M_DI experiment. The separate diecast_twin directory provides the MCP client. For a replay without this environment, use the saved requests and answers above.

Start llama.cpp b12722 with the first verified shard from protocol.json, placing all three shards in the same directory. The server only needs loopback access.

~~~sh
llama-server -m qwen2.5-14b-instruct-q4_k_m-00001-of-00003.gguf --alias qwen14-di --host 127.0.0.1 --port 18514 -np 2 -c 8192 -ngl 99 --no-webui --no-warmup --metrics --jinja --threads 4 -b 1024 -ub 256
python -B run_scale14.py --study /path/to/A2M_DI --out new_run
~~~

Copy audit_scale14.py into new_run and run it there with `--extract --write` to build a new portable archive and tables. The runner keeps completed calls by request identity when resumed. For any autonomous acquisition of the independent measurement, both continuations revert to the initial pretest dialogue. The summary tracks these resets. Fresh generations can vary even when a seed is repeated.
