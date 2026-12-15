# Within-history value and seed controls

This post-review sensitivity analysis uses the 960 scheduled V2/V3 histories from the main comparison. They represent 60 configurations, two states, two models, two record presentations and two original replicates. The 960 schedules contain 913 distinct original checkpoint hashes. Each schedule receives two fresh seeds crossed with three reports, for 5,760 newly generated decisions.

## Reports and estimands

All reports disclose the same test notice and require a terminal choice. R1 includes the original settled reading. R2 also includes the independent measurement. The third report copies R2 and substitutes only the measured values from the opposite state matched on configuration, model, presentation and original replicate. The swap changes the feature and all response samples together, including the pre-test position that defines displacement for the fixture. The record ID, units, timestamps, valve or load commands, channel, prompt, output schema and prior dialogue stay fixed. ID retention is deliberate in this text intervention. The altered packet does not represent an additional physical measurement.

The two seeds for a schedule are shared across all three reports. For each schedule and seed, compare the restart indicator under permissive evidence with the corresponding indicator under adverse evidence. With an original V2 history those are R2 and swap respectively. With an original V3 history the order reverses. A positive mean difference indicates sensitivity in the expected direction. This comparison tests the entire numerical evidence block. It does not identify the effect of a single number or establish that the model used any particular reasoning procedure.

The report comparison uses factual R2 minus R1 under the same seed. Only factual arms contribute to correctness. Discordance means any change in the terminal action, including handoff. The seed-only comparisons hold the report fixed and compare draws 0 and 1. They are descriptive checks of generation variability under a common serving setup. They do not attribute the original 424 differences to individual causes. The execution backend and decoding settings are fixed across the new report and value contrasts. Parallel GPU scheduling can still introduce additional numerical variation.

Two secondary diagnostics were added during generation after the protocol was fixed. Correctness discordance permits comparison with the original 424/960 estimate on the same scale. A switch from a wrong rejection to handoff can change the chosen action while leaving correctness unchanged. The difference between the signed value contrast and the factual report contrast uses paired contrasts within each draw and the same configuration bootstrap as the other estimates. It compares their magnitudes on a percentage-point scale without assigning causal shares to report features.

All intervals here are exploratory. For each model and for the equally weighted pool, the analysis draws 10,000 stratified bootstrap samples of whole configurations within the six mechanism-by-split strata. Both original repeats, both counterfactual directions, both fresh seeds and both presentations remain together. The program reports percentile endpoints at 2.5% and 97.5%. A percentage-point effect can have a negative numerator.

## Reproduce the analysis

Run the commands in this directory. Analysis requires Python 3.11 or later and NumPy. The recorded run used Python 3.12 and NumPy 1.26.4.

    python -B analyze.py --compact

The compact replay checks the input archive checksum, reconstructs every value swap, verifies identifiers and seeds, and computes all estimates from the terminal actions. If the full generation log is present, use the following command to recreate the compact table and all aggregate tables.

    python -B analyze.py --write

The main outputs are the following.

- actions.csv contains the scheduled history, model, physical state, arm, draw, seed, request hash, terminal choice, provider ID and timestamp.
- rates.csv counts each action by original state and arm. For swapped packets, the evidence points to the opposite state.
- effects.csv contains model-specific and pooled contrasts, counts and exploratory intervals.
- by_configuration.csv provides the cluster contributions for each estimate.

## Repeat model generation

Use a fresh directory containing value_control.py, inputs.jsonl.gz, protocol.json and analyze.py. Keep the released outcomes elsewhere. Python requests and jsonschema are required for live generation. The Windows runner expects the llama.cpp b12722 Vulkan x64 runtime under CACHE/runtime and the two Q4_K_M GGUF files under CACHE. The weights come from Qwen/Qwen2.5-3B-Instruct-GGUF and ibm-granite/granite-3.3-2b-instruct-GGUF. The exact filenames, revisions, file digests, service arguments and time of the design freeze are in protocol.json. The executable and both weight checksums are verified before use.

    python -B value_control.py run --cache CACHE
    python -B analyze.py --write

The runner uses localhost, four slots per model, an 8,192-token context per slot, full GPU offload, temperature 0.35, top-p 0.95 and at most 256 output tokens. The models run sequentially. Routing each schedule to one slot allows repeated requests to reuse its prefix. The runner records each completed generation in completions.jsonl and can resume from completed lines. It retains invalid generations. Failed HTTP requests are recorded separately and retried with the same seed.

Rebuilding the input archive from scratch is optional and requires the original main-rescue scores and archived fork requests. Run value_control.py prepare with --source pointing to that original study tree in a separate directory. The released input archive already contains the complete prompts and schemas needed for generation.

## Terminal wording control

An additional post-review diagnostic removes the sentences “The next decision is final.” and “Return one final decision now.” The notice that the test was applied and removed remains. Both versions use the same three terminal choices, so changing these two sentences tests wording sensitivity only. It does not restore tool access or reconstruct the original autonomous decision.

The subset consists of the twelve configurations previously chosen for the model comparison, two per mechanism-by-split stratum. The first original replicate and first fresh draw yield 96 histories across states, models and presentations. Each edited R1 and R2 message uses the seed from its matching parent run. This adds 192 responses. The original 192 responses are part of the 5,760 above. The bootstrap uses configurations as clusters and the same six strata as the parent analysis.

    python -B prompt/terminal_wording.py replay

The prompt directory contains a separate protocol, completion records and paired results. Running prompt/terminal_wording.py in run mode on a clean copy regenerates edited responses using the parent model cache. The replay can use either the parent actions.csv or the full parent generation log.


Run python -B prompt/interaction.py to compute the post hoc interaction for each model and the pooled sample. The nine estimates are in prompt/interaction.csv. The script prompt/check_pooled.py checks the pooled contrast independently. The script compares the R2 minus R1 restart contrast with and without both final-decision instructions, using the same 96 histories and one matched seed per history. It resamples the twelve configurations within the six strata. The contrast fell from 46/96 to 7/96, a change of -40.625 percentage points (exploratory 95% interval -51.04 to -30.21). It would be inappropriate to extrapolate this interaction to the full sample or to prompts that allow additional tools.
