"""Report observed local-judge resources separately from unknown telemetry and queue overlap."""
from collections import defaultdict
from statistics import median,quantiles
import main_judges as m


def run():
    jobs=list(m.schedule())
    rows=defaultdict(list)
    for job in jobs:
        dest=m.case_location(job)
        name="/".join((job["judge"],job["judge_family"],job["model"],job["experiment"]))
        capture=m.read(dest)["prompt_capture"] if dest.is_file() else None
        rows[name].append(capture)
    table={}
    for k,items in sorted(rows.items()):
        caps=[r for r in items if r is not None]
        seconds=[r["duration_s"] for r in caps if isinstance(r.get("duration_s"),(int,float))]
        rates={}
        for term in ("input_tokens","output_tokens"):
            observed=[r[term] for r in caps if isinstance(r.get(term),int) and r[term]>0]
            rates[term]={"sum_positive_reported":sum(observed),"n_positive":len(observed),
                         "n_zero_or_unknown":len(caps)-len(observed)}
        table[k]={"planned":len(items),"captured":len(caps),"response_text_present":sum(bool(r.get("response")) for r in caps),
                  "recorded_latency_count":len(seconds),"sum_provider_latency_s":sum(seconds),"p50_s":median(seconds) if seconds else None,
                  "p95_s":quantiles(seconds,n=100,method="inclusive")[94] if len(seconds)>1 else None,"tokens":rates}
    m.save(m.TOP/"measurements.json",{"strata":table,"local_external_charge_usd":0,"energy_bill":None,
        "interpretation":"summed overlapping provider durations are not elapsed wall time or GPU hours; LiteLLM's unobserved-token fallback can be zero so positive sums retain explicit completeness"})
    print("resources",sum(r["captured"] for r in table.values()))


if __name__=="__main__":
    run()
