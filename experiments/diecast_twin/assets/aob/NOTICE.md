# AssetOpsBench replay extracts

IBM AssetOpsBench is distributed under Apache License 2.0. The bundled license is copied from the pinned IBM repository. The Hugging Face dataset card also declares Apache-2.0. The UCI source for the air compressor is *MetroPT-3 Dataset*, Narjes Davari, Bruno Veloso, Rita Ribeiro and João Gama (2021), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Cite both IBM and the UCI authors when redistributing the derived compressor data. The chiller values come from the IBM seed. Its file gives no per-sensor unit declaration for condenser water flow.

- [IBM repository](https://github.com/IBM/AssetOpsBench/tree/0d044061ab3ffd4b213ddf6a0868c360d7e9667c)
- [IBM dataset card](https://huggingface.co/datasets/ibm-research/AssetOpsBench/blob/5e25bb7f2cd37fb68b9a9e1f99d170ca5be7ce17/README.md)
- [UCI MetroPT-3 and source failure reports](https://doi.org/10.24432/C5VW3R)
- [AssetOpsBench paper](https://arxiv.org/abs/2506.03828)

## Local transformations

The sensor CSVs retain selected original channel names, finite numeric values and original timestamp strings. Rows are sorted chronologically. An empty or absent reading stays unavailable. Values are never interpolated or converted to mold-branch flow or plant acceptance limits. See `manifest.json` for immutable source URLs and SHA-256 digests. The matching local output hashes cover the CSVs, catalog and license. Rebuild from the project folder with `python tools/sync_aob.py`, or compare a fresh rebuild against the local files using `python tools/sync_aob.py --check`.

| Source | Extract |
| --- | --- |
| `metro_pump_1.json` | Air compressor `mp_1`. The interval April 10–26, 2020 contains 408 hourly timestamps, of which 343 contain finite readings in the six retained channels. |
| `chiller_6.json` | Asset ID `Chiller 6`. The June 2020 seed contains 2,896 original timestamped rows, including 2,880 with a reading in at least one of the three retained channels. Condenser water flow has 2,876 actual values. Some channels are observed at slightly different times. |
| `asset_profile_sample.json`, `workorders.csv` | Asset profile `Chiller 6` and work order asset number `CHILLER6` both reference site `MAIN` and location `MAIN-MECH-CH6`. The local alias table uses this explicit match. Chiller work order 1000045 is awaiting approval and has no actual finish. Site `MAIN` by itself is insufficient to connect this equipment to the air compressor or any local production line. |
| `all_utterance.jsonl`, `compressor_utterance.jsonl` | Four public question texts and their source line numbers. Answer keys, hints, failure-event labels and suggested sensors are omitted. Scenario #411 concerns equipment `CWC04009` in 2017. The three seed work orders do not include that equipment. |

## Hydraulic diagnosis pilots

The separate hydraulic diagnosis pilots use IBM's cycle means paired with component
settings from *Condition Monitoring of Hydraulic Systems*, Nikolai Helwig,
Eliseo Pignanelli and Andreas Schütze (2015), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The pilot inputs contain derived calibration medians and selected measured cycles.
The builders compare every one of the 17 channel means across 2,205 cycles before
joining the independently supplied component settings. Source checksums and
selection procedures are recorded in each pilot input. [Original rig data](https://doi.org/10.24432/C5CW21) · [IBM hydraulic series](https://github.com/IBM/AssetOpsBench/blob/0d044061ab3ffd4b213ddf6a0868c360d7e9667c/src/couchdb/scenarios_data/shared/iot/hydraulic_pump_1.json).

## Replay clock and evidence

ISO timestamps without offsets use a UTC comparison clock in this replay. This convention permits consistent queries and does not establish the source site's physical time zone or synchronization with Isaac Sim. Query the original source date explicitly when using an episode from a different local date.

Readings use a half-open window and an inclusive as-of cutoff. A channel's coverage is its count of occupied nominal time bins. Off-grid samples remain at the original timestamps. Freshness is reported separately and uses a replay default of two nominal intervals. This default describes the replay, not a manufacturer-validated production limit. The work order snapshot has no approval audit history. Future plan dates can be displayed as plans; actual completion is gated by its timestamp.

For #1003 the UCI incident report records an April 18 air leak. The April 19 maintenance date is a premise in the IBM question. The subsequent April 20–26 panel-pressure series contains 118 finite hourly readings out of 168 expected. At 00:00 on April 27, the newest reading is 46 hours old. An April 27–May 3 query for the chiller yields no sensor data in this release. Its April 28 work order can still be read after its report timestamp.
