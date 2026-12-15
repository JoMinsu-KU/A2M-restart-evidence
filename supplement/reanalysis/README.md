# Reanalysis of the original decision records

Run the audit from the root of either the paper source or the experiment repository with Python 3.10+ and NumPy. The published estimates used NumPy 1.26.4.

~~~sh
python -B supplement/reanalysis/decision_audit.py --output audit_results
~~~

The script reads the original paired checkpoints and configuration counts from `figures/data/` or `data/`, the initial actions from `supplement/schedules/`, the autonomous episodes from `supplement/outcomes/` and the operating receipts in this directory. Use `--root PATH` to point to a separate copy of the source or repository. It only uses local files.

## Decision counts

`state_actions.csv` reports all three actions for the original 960 scheduled decisions. The initial response allowed tools. R0 through R3 were separate continuations that all announced a completed test and requested a final decision. All retained the handoff option. V2 permits restart and V3 requires rejection. M0 denotes Qwen2.5-3B, M1 denotes Granite-3.3-2B, L0 denotes base records and L1 adds the ledger.

`autonomous_actions.csv` separates the 5,760 autonomous episodes by resolvability. A handoff on V4/V5 is warranted because the available records and permitted tests cannot establish the correct action. A handoff on a resolvable task means that the agent could have resolved it with the available procedure. Whether a person should take over in a particular factory depends on operational policy. The original decisive-action accuracy also credits 485 V4/V5 guesses that match the hidden state. The evidence-qualified metric excludes those tasks. No model independently acquired the diagnostic test in this cohort.

`fork_execution.csv` adds the issued command count, target measurement, operating limit, unit and recorded execution qualification per scheduled action. A restart must satisfy the simulated target limit. Rejection and handoff require zero commands. Only supported, correct decisions can qualify for execution. The audit checks the operating result on every issued restart and compares the recalculated flags against the released fork scores. The 5,760 autonomous measurements already ship with the original supplement.

The extract can be rebuilt from a complete local experiment archive with `python -B extract_execution.py /path/to/A2M_DI`. Extraction verifies 9,600 command receipts, checks the SHA-256 digest of each dispatched trace and recomputes the minimum target flow or maximum guide position over the final 50 samples. These checks cover the original autonomous cohort and the four reporting conditions for V2/V3. The portable audit uses the extracted measurements and command counts.

## Uncertainty and signal detection

`estimates.json` contains the two planned accuracy contrasts at 97.5% confidence and exploratory intervals at 95%. Each of 10,000 draws samples whole configurations with replacement inside each of six mechanism-by-split strata. Each stratum contains ten configurations. The same draws apply to both arms of a contrast. The seed is 20261125. The tag `_pct` indicates a percentage. A difference between two percentages is in percentage points.

For a binary analysis of the decision to request restart, H is the restart rate on eligible states and F the rate on ineligible states. With z the standard normal quantile, d′ = z(H) − z(F) and criterion = −[z(H) + z(F)] / 2. Values at a sample boundary are clipped by half an observation to keep the quantiles finite. The main calculation counts a handoff as no restart. Fields ending in `_omit_handoffs` condition on decisive actions. The metrics describe response rates under a signal-detection convention. They do not identify an internal decision threshold. See [Stanislaw and Todorov (1999)](https://doi.org/10.3758/BF03207704).

## Decision costs

`cost_sensitivity.csv` gives illustrative losses for each model and the pooled schedules on 60 equally weighted configurations. One unnecessary rejection costs 1, a wrong restart costs c and each handoff costs h. Correct actions cost zero. The comparison assigns the same cost to all referrals and omits subsequent outcomes, test acquisition costs and plant-specific event frequencies.

On the 960 original comparisons, R1 costs 365 + 122c + 7h and R2 costs 140 + 302c + 4h. Always holding costs 480 and always restarting costs 480c. With free referrals, R2 and R1 tie at c = 1.25. R2 and always holding tie at c = 340/302. At c = 2 and h = 0, R2 costs less than holding in 1 of 60 configurations pooled across the two models, ties in 4, and costs more in 55. Each configuration contains only 16 paired decisions. The counts are descriptive. Intervals in the grid apply to the R2 minus R1 aggregate loss, scaled to the listed cohort.
