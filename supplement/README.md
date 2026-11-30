# Review supplement

The same supplement accompanies the manuscript source and the reviewer repository. Run the following checks from the supplement directory with Python 3.10 or later. The offline checks use the included inputs. Only the bootstrap and figure helpers need NumPy and Matplotlib.

~~~sh
python -B ibm/audit_ibm_intervals.py
python -B outcomes/replay_outcomes.py
~~~

In the reviewer repository, use the root-level paired decision table for the schedule check. In the manuscript source archive, use the copy under figures.

~~~sh
python -B schedules/replay_review.py ../data/paired_checkpoints.csv
# From the supplement directory inside the manuscript source archive
python -B schedules/replay_review.py ../figures/data/paired_checkpoints.csv
~~~

The schedules directory contains the initial actions for 960 forked model decisions, all recorded paired action counts, 14B responses by operating state, initialization attempt receipts and four complete JSON reports from one checkpoint. Its autonomous-action file is the version joined to checkpoint hashes. The outcomes directory adds operating receipts, individual GPT and judge outcomes, factory tasks, candidate records and sensor samples. These are projections of actual recorded decisions. The outputs can be recounted without access to the full transport logs. See each source-specific README for field definitions and original licenses.

The post hoc identical-report control has one configuration in each mechanism-by-split stratum, both eligibility states and both local models. The report and response schema are held fixed within each repeated pair. Its archived inputs, two scheduled seeds, completions and operational amendment record which aspects of the rerun matched the original runtime. The same two seeds are paired across report versions. The replay checks scheduled identities and seed allocation and counts terminal action disagreement. A full inference replay requires the pinned GGUF weights, llama.cpp, requests and jsonschema. Running repeat_control.py --replay uses locally served models on the ports in that file. Run inference in a fresh copy of the control folder with the recorded completions moved aside to preserve the archived outcomes.

The IBM folder inventories the three reference-bearing CouchDB demonstrations in the fixed release. Its denominator does not include external scenario collections. The bookended factory windows are from Mendeley Data version 2, DOI 10.17632/ypzswhhzh9.2. The controlled restart episodes are simulations.
