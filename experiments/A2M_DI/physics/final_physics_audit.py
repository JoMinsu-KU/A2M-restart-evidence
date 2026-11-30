"""Seal all physical receipts after the primary and secondary operating audits have completed."""
from collections import Counter
import hashlib
import json
from pathlib import Path

from config import ROOT,load,save


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    audits=ROOT/"audits"
    stages={}
    for stage,planned in (("dev3",36),("pilot",384),("pilot_rescue",48),
                          ("main",5760),("main_rescue",7680),("s14",240)):
        path=audits/f"live_operations_{stage}.json"
        proof=load(path)
        if proof["planned"]!=planned or proof["acquired"]!=planned:raise ValueError("Incomplete "+stage)
        actual=proof["period_and_command_checks"]["counts"]
        if set(actual)-{"executed","no_drive"} or sum(actual.values())!=proof["emitted_terminal"]:
            raise ValueError("Unresolved terminal actions at "+stage)
        if proof["comparison"]["missing_exact_history_references"]:
            raise ValueError("Incomplete same-history physical validation at "+stage)
        stages[stage]={"proof_sha256":digest(path.read_bytes()),"planned":planned,
            "terminal":proof["emitted_terminal"],"nonterminal":proof["without_terminal"],
            "operating_disagreements":len(proof["comparison"]["disagreements"]),**actual}
    other={}
    for tag in ("pilot_classical","id_classical","ood_classical","e4"):
        path=audits/f"dispatch_{tag}.json"
        raw=load(path)
        counter=load(audits/f"postcondition_agreement_{tag}.json")
        if counter.get("missing_exact_history_references"):
            raise ValueError("Independent physical checkout failed for "+tag)
        other[tag]={"proof_sha256":digest(path.read_bytes()),"operating_disagreements":len(counter["disagreements"]),**raw["counts"]}
    src=ROOT/"dispatch/intents";out=ROOT/"dispatch/receipts"
    submitted={p.name for p in src.glob("*.json")}
    finished={p.name for p in out.glob("*.json")}
    if submitted!=finished:raise ValueError(f"Unreconciled submissions or extra receipts: {len(submitted^finished)}")
    tally=Counter()
    all_hash=hashlib.sha256()
    for name in sorted(submitted):
        receipt=(out/name).read_bytes()
        record=json.loads(receipt)
        tally[record["status"]]+=1
        descriptor=name+" "+digest((src/name).read_bytes())+" "+digest(receipt)+"\n"
        all_hash.update(descriptor.encode("utf8"))
    requests=[]
    for p in sorted((ROOT/"dispatch/history_requests").glob("*.json")):
        q=load(p);proof=audits/f"{q['split']}_F3_240_prefix{q['n']}.json"
        independent=audits/f"independent_{q['split']}_{q['n']}.json"
        if not proof.exists() or not independent.exists():raise ValueError("A requested physical history was not independently certified")
        requests.append({"request":p.name,"proof_sha256":digest(proof.read_bytes()),
                         "independent_sha256":digest(independent.read_bytes())})
    splits={}
    for s in ("dev","pilot","id","ood"):
        proofs=sorted(audits.glob(f"independent_{s}_*.json"))
        splits[s]={load(p)["prefix"]:digest(p.read_bytes()) for p in proofs}
    extra=ROOT/"development_negative_controls"
    dynamic=load(extra/"audit.json")
    summary={"schema":1,"frozen_protocol":load(audits/"physical_protocol_freeze.json"),
        "model_operating_audits":stages,"other_operating_audits":other,
        "all_submitted_and_reconciled":len(submitted),"all_receipt_status":dict(tally),
        "overall_ledger_denominator":"All simulator broker submissions, including earlier developmental rounds. Use stage-specific row counts for statistical denominators.",
        "all_intent_receipt_pair_sha256":all_hash.hexdigest(),
        "three_family_independent_native_audits":splits,"registered_deep_history_requests":requests,
        "post_primary_development_dynamics":{"configurations":len(dynamic["pairs_240hz"]),
            "raw_trajectories":len(list((extra/"raw").glob("*.json.gz"))),
            "protocol_sha256":digest((extra/"protocol.json").read_bytes()),
            "audit_sha256":digest((extra/"audit.json").read_bytes())},
        "scope":"Separate logical policy replicas share preacquired information packets. Every submitted resume has a new operating simulation."}
    target=audits/"final_physics_audit.json"
    save(target,summary)
    print("Sealed",len(submitted),"submitted simulator decisions",dict(tally),"output",target)


if __name__=="__main__":main()
