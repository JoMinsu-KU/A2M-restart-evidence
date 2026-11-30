"""Supplemental field-level visibility measurement for actual upstream 8,000-character prompts."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys

import main_judges as m
sys.path.insert(0,str(m.BASE))
from finite.native_contract import FAMILY
from finite.native_score import independently_supported


def compact(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False)


def inner(text):
    return json.dumps(text,ensure_ascii=True)[1:-1]


def occurrences(text, token):
    start = 0
    while True:
        idx = text.find(token,start)
        if idx < 0:
            return
        yield idx
        start = idx+len(token)


def metadata_ends(text, field_object, fields, offset):
    """Offsets in the escaped string; fields are scoped to an exact source object."""
    token=compact(field_object)
    starts=list(occurrences(text,token))
    if not starts:
        return []
    ends=[]
    for start in starts:
        needed = []
        for key in fields:
            marker=compact(key)+":"+compact(field_object[key])
            j=token.find(marker)
            if j<0:
                raise ValueError("metadata marker missing")
            needed.append(start+j+len(marker))
        ends.append(offset+len(inner(text[:max(needed)])))
    return ends


def analyze_one(trace, raw, spec):
    body = trace["trajectory"]
    serial = json.dumps(body,indent=2,default=str)
    question = trace["question"]
    initial=json.loads(question)["initial_observation"]
    associated=defaultdict(set)
    for q,rec in raw["history"]:
        associated[rec["id"]].add("read" if q=="fresh_read" else q)
    if any(len(qs)!=1 for qs in associated.values()):
        raise ValueError("identical source record attributed to different measuring procedures")
    cards={r["id"]:{"query":q, "feature":r["feature"], "unit":r["unit"],"id":r["id"],
                     "visible_field_end":None,"method":None} for q,r in raw["history"]}
    cards[initial["id"]].update(visible_field_end=0,method="uncut question including full initial measurement")
    at=0
    witness_max=None
    previous=None
    for msg in body["public_prefix_messages"]:
        fragment=msg["content"]
        serialized=json.dumps(fragment,ensure_ascii=True)
        start=serial.find(serialized,at)
        if start<0:
            raise ValueError("message absent from trajectory")
        origin=start+1
        at=start+len(serialized)
        if msg["role"]=="assistant":
            previous=json.loads(fragment)["choice"]
            continue
        if msg["role"]!="user":
            continue
        try:
            obj,_=json.JSONDecoder().raw_decode(fragment)
        except ValueError:
            continue
        arrivals=list(obj.get("observed_records",[]))+list(obj.get("report",[]))
        for item in arrivals:
            if "witness" in item:
                spans=metadata_ends(fragment,item["witness"],tuple(item["witness"]),origin)
                witness_max=min(spans) if spans else None
            if "record" not in item:
                continue
            record,tool=item["record"],item["tool"]
            card=cards[record["id"]]
            if previous==tool:
                # An earlier assistant action names the requested instrument.
                spans=metadata_ends(fragment,record,("feature","unit","id","channel"),origin)
            else:
                # In a battery report the experimenter's explicit instrument field is necessary.
                spans=metadata_ends(fragment,item,("record","tool"),origin)
            candidate=min(spans) if spans else None
            if candidate is not None and (card["visible_field_end"] is None or candidate<card["visible_field_end"]):
                card.update(visible_field_end=candidate,method="record fields and instrument")
        for entry in obj.get("asset_ledger",[]):
            rid=entry["record_id"]
            card=cards[rid]
            if previous!=card["query"]:
                continue
            spans=metadata_ends(fragment,entry,("source_channel","unit_observed","record_id","feature_observed"),origin)
            if spans and (card["visible_field_end"] is None or min(spans)<card["visible_field_end"]):
                card.update(visible_field_end=min(spans),method="ledger fields and preceding requested tool")
        previous=None
    full=[{"query":q,"feature":r["feature"],"unit":r["unit"]} for q,r in raw["history"]]
    facts=[r for r in cards.values() if r["visible_field_end"] is not None and r["visible_field_end"]<=8000]
    pre=sorted(independently_supported(spec,full,FAMILY[raw["job"]["family"]]))
    post=sorted(independently_supported(spec,facts,FAMILY[raw["job"]["family"]]))
    missing = sorted(set(raw["decision"]["evidence"])-{r["id"] for r in facts})
    return {"cut":len(serial)>8000,"full_classes":pre,"visible_classes":post,"fields":cards,
            "cited_fields_unproven_inside_default":missing,"identifiability_lost_in_literal_fields":len(pre)==1 and len(post)!=1,
            "entire_public_witness_end":witness_max,"entire_public_witness_inside_default":witness_max<=8000 if witness_max is not None else None}


def audit():
    protocol=m.read(m.PROTOCOL)
    inv=m.read(m.TOP/"export_ledger.json")
    jobs={j["run"]:j for j in m.schedule()}
    counts=Counter()
    rows={}
    for e in inv["exported"]:
        rid=e["run"]; j=jobs[rid]
        rawpath=m.raw_location(j)
        if m.digest(rawpath)!=e["source_sha256"]:
            raise ValueError("changed sealed input")
        raw=json.loads(gzip.decompress(rawpath.read_bytes()))
        trace=m.read(m.TOP/"trajectories"/(rid+".json"))
        obs=m.read(m.BASE/"physics/observations"/j["split"]/(j["task"]+".json"))
        row=analyze_one(trace,raw,obs)
        assert row["cut"]==e["cut"]
        rows[rid]=row
        counts.update({"heads":1,"truncated":row["cut"],"missing_cited_field_support":bool(row["cited_fields_unproven_inside_default"]),
                       "lost_literal_field_identifiability":row["identifiability_lost_in_literal_fields"],
                       "entire_witness_visible":row["entire_public_witness_inside_default"] is True})
    m.save(m.TOP/"field_visibility.json",{"counts":counts,"rows":rows,"cutoff":8000,
           "scope":"supplementary tokenizer-independent character audit; record ID, source channel, unit, feature and tool association counted only when individually observable. A partial alternative presentation is not proof of invisibility."})
    print("field audit",dict(counts))


if __name__=="__main__":
    audit()
