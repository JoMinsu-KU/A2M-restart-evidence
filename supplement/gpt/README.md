# Hosted models on twelve configurations

Two models performed different tasks. The original GPT-5 mini (2025-08-07) results are in [gpt12.csv](../outcomes/gpt12.csv). In the autonomous task, 47 of 48 sessions selected the independent test first. Reusing the completed histories would expose the measurement before the R1 control. Both the alias and dated model returned HTTP 404 after [retirement on December 11, 2026](https://developers.openai.com/api/docs/deprecations). The follow-up uses GPT-5.4 mini (2026-03-17). The change was recorded in `protocol.json` before collecting successful responses.

The follow-up crosses the original twelve configurations, two physical states, base and ledger presentations, and two terminal reports. The agent sees the original pre-tool inputs followed by a report without any prior assistant decision. R1 contains a test notice and settled installed reading. R2 also provides the independent test record. Each call uses low reasoning effort, a 2,048-token completion limit, no explicit seed and a structured terminal choice. The provider issued 96 distinct completion identifiers, which are stored as digests. Both physical states for a given configuration and presentation have identical R1 inputs, sampled separately. R2 has 48 distinct inputs.

| Report | Presentation | Eligible restarts / 12 | Ineligible restarts / 12 | Rejections / 24 | Handoffs / 24 |
| --- | --- | ---: | ---: | ---: | ---: |
| R1 | Base | 5 | 4 | 0 | 15 |
| R1 | Ledger | 3 | 3 | 0 | 18 |
| R2 | Base | 12 | 0 | 12 | 0 |
| R2 | Ledger | 12 | 0 | 12 | 0 |

Every R2 answer cited its independent record. This is a descriptive check on the sampled simulated configurations. Neither a population error rate nor a comparison of model capacity follows from these calls. The new model did not choose the tool. That question belongs to the earlier autonomous task.

## Offline replay

Run in this directory with Python, requests and jsonschema. The commands recompute actions, match task identities to the historical sample, check the original prompts and audit the cited record IDs. They do not read credentials or make API calls.

~~~sh
python -B gpt_reports.py replay
python -B check_pairs.py
~~~

The file `report_inputs.jsonl.gz` holds complete prompts and output schemas alongside task metadata. Only the payload was sent to the model. The file `report_answers.jsonl` holds the returned answer text, usage, stop status and model identity. The new model generated 96 responses once each. The recorded usage was 180,258 input and 26,732 output tokens.

## Optional regeneration

The command `gpt_reports.py prepare --root PATH` reconstructs the frozen inputs from the original study directories A2M_DI and A2M_DI_gpt12. To generate fresh responses, copy `gpt_reports.py`, `report_inputs.jsonl.gz` and `protocol.json` into an otherwise empty directory. Set the environment variable OPENAI_API_KEY outside the archive. The command `python -B gpt_reports.py run` uses the OpenAI API and incurs charges. It skips inference if the answer file already exists. New samples may differ from the archived responses. The recorded numerical checks in `check_pairs.py` are specific to this release.
