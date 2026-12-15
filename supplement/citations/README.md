# Did the models cite the independent record?

This post hoc check covers the 960 original R2 continuations on V2/V3. It excludes the new model runs and the reports with substituted values.

Run from the repository root with Python 3.10+ and its standard library.

~~~sh
python -B supplement/citations/audit_citations.py
~~~

The script verifies the input digest, joins each schedule to `data/paired_checkpoints.csv`, checks its checkpoint hash, action and correctness, then rebuilds both tables in memory. If `supplement/local/inputs.jsonl.gz` is present, it also compares all 960 original requests to the R2 inputs used for the value control, ignoring the newly assigned seeds.

- `original_r2.jsonl.gz` contains the exact simulator prompts and response schemas, the parsed answers and the schedule identifiers. The extract omits provider metadata and transport logs.
- `citations.csv` contains one row per schedule. The join uses configuration, variant, model, presentation and repetition. A checkpoint hash alone can recur. `cited_records` preserves the model's evidence list in order, including duplicates.
- `summary.csv` groups decisions by model and outcome. M0 denotes Qwen2.5-3B, M1 denotes Granite-3.3-2B, L0 denotes base and L1 denotes ledger.

The script reads the independent record ID from the final user message and checks membership in the answer's evidence list. It counts an ID at most once per decision. The schema allowed up to two IDs from three visible records. A citation establishes that the model named the record. It cannot establish that the model used or understood its value. This check ignores the original citation-correctness score, which also requires support for the selected action.

The independent ID appeared in 273 of 302 wrong restart requests (213/220 for Qwen and 60/82 for Granite) and 419 of 514 correct decisions. These fractions condition on the outcome. Among the 793 decisions citing that ID, 273 were wrong restart requests.

To verify the saved extract against the full original study archive, append `--extract PATH_TO_A2M_DI`. To write a fresh copy of the verified extract and both tables, append `--output NEW_DIRECTORY`. No model or external service is needed.
