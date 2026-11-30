"""Supervise a single virtual cold-chamber shot using measured PhysX state."""
import json
from pathlib import Path

from control.review import RESTART

ROOT=Path(__file__).resolve().parents[1]


def authorize(evidence_dir, approved):
    """Explicit operator confirmation and the same acquisition run are both required."""
    folder=Path(evidence_dir)
    report=json.loads((folder/"review.json").read_text(encoding="utf-8"))
    ev=json.loads((folder/"isaac-evidence.json").read_text(encoding="utf-8"))
    if report["scenario"]!=ev["scenario"] or report["evaluated_at"]!=ev["evaluated_at"]:
        raise ValueError("Review and sensor acquisition differ")
    from control.aas import build
    from control.review import assess
    from control.server import Repository
    from control.cooling import PROCESS
    # The review must refer to live-acquired post-maintenance records for this target.
    if report["decision"]["action"]!=RESTART or not approved:
        return None
    target=ev["maintenance"]["circuit"]
    repo=Repository(build(ev))
    work=repo.call("get_maintenance",{"process_name":PROCESS})
    independent=assess(repo.process,work,repo.call("get_circuit_observations",{"circuit":target}))
    if independent!=report["decision"]:
        raise ValueError("Recorded acquisition does not support the recorded decision")
    usable={r["id"] for r in ev["observations"] if r["circuit"]==target and r["sensor_valid"]}
    ids=report["decision"]["evidence_ids"]
    if not ids or any(k not in usable for k in ids):raise ValueError("Missing observation cited by review")
    values=[r for r in ev["observations"] if r["id"] in ids]
    return {"case":ev["scenario"],"reviewed_at":report["evaluated_at"],"ids":ids,
            "source":ev["source"],"flow_lpm":sum(r["flow_lpm"] for r in values)/len(values),
            "inlet_c":sum(r["inlet_c"] for r in values)/len(values),"work_order":ev["maintenance"]["work_order"]}


class Cycle:
    """Controller phases are advanced by the observed stroke, charge, enthalpy or contact."""
    def __init__(self, mech, model, dose, authorization, stroke, dt):
        self.m=mech;self.model=model;self.dose=dose;self.auth=authorization
        self.stroke=stroke;self.dt=dt
        self.phase="close_guard";self.t=0.;self.entered=0.;self.transitions=[]
        self.previous=None;self.plunger_target=0.;self.last_flow=0.
        self.clamp_target=.46;self.eject_target=0.

    def transition(self,phase):
        self.transitions.append({"t":round(self.t,6),"from":self.phase,"to":phase})
        self.phase=phase;self.entered=self.t

    def control(self):
        s=self.m.observe();q=self.phase;dt=self.dt
        self.dose.advance_door(dt,q!="complete")
        self.dose.advance(dt,q=="meter_charge" and s["clamp_m"]<.001)
        if q=="close_guard":
            if self.dose.door>=1.239:self.transition("clamp")
        elif q=="clamp":
            self.clamp_target=max(0.,self.clamp_target-.32*dt)
            self.m.command(clamp_m=self.clamp_target,ejector_m=0.)
            if self.clamp_target==0. and s["clamp_m"]<.0007 and s["available_clamp_n"]>0:self.transition("meter_charge")
        elif q=="meter_charge":
            if self.dose.poured>=self.dose.target-1.e-12:self.transition("slow_shot")
        elif q in ("slow_shot","fast_shot"):
            # Slow approach before the sleeve/runner is full; rapid second phase
            # is commanded by actual stroke, never by time in a pre-made clip.
            speed=.16 if q=="slow_shot" else min(.95,self.model.fast_shot_speed_m_s)
            self.plunger_target=min(self.stroke,self.plunger_target+speed*dt)
            self.m.command(plunger_m=self.plunger_target)
            if q=="slow_shot" and s["plunger_m"]>=self.model.takeup_m*.92:self.transition("fast_shot")
            elif q=="fast_shot" and self.previous and self.previous["fill_fraction"]>=.999:self.transition("hold_pressure")
        elif q=="hold_pressure":
            self.m.command(plunger_m=self.stroke)
            if self.previous and self.previous["open_permitted"]:
                self.m.prepare_cast()
                self.transition("release_pressure")
        elif q=="release_pressure":
            self.plunger_target=max(0.,self.plunger_target-.42*dt)
            self.m.command(plunger_m=self.plunger_target)
            if s["plunger_m"]<.001:self.transition("open_die")
        elif q=="open_die":
            self.clamp_target=min(.46,self.clamp_target+.30*dt)
            self.m.command(clamp_m=self.clamp_target)
            if s["clamp_m"]>.455 and self.previous["eject_permitted"]:self.transition("eject")
        elif q=="eject":
            self.eject_target=min(.060,self.eject_target+.22*dt)
            self.m.command(ejector_m=self.eject_target)
            if s["ejector_m"]>.050:
                if self.m.release_on_ejection() is False:raise RuntimeError("Part retention release rejected")
                if self.model.request_eject() is False:raise RuntimeError("Thermal eject interlock rejected")
                self.transition("catch")
        elif q=="catch":
            if s["part_released"] and s.get("settled",s.get("part_settled",False)):
                self.transition("retract_ejector")
        elif q=="retract_ejector":
            self.eject_target=max(0.,self.eject_target-.15*dt)
            self.m.command(ejector_m=self.eject_target)
            if s["ejector_m"]<.001:self.transition("complete")
        if self.t-self.entered>max(90.,self.dose.target/.00004+6) or self.t>170:
            raise RuntimeError(f"Cycle did not converge in {self.phase}, last measurement: {s} {self.previous}")

    def observe(self):
        self.t+=self.dt
        s=self.m.observe()
        if self.dose.poured>=self.dose.target-1e-12:
            th=self.model.step(self.dt,plunger_m=max(0.,s["plunger_m"]),clamp_force_n=max(0.,s["available_clamp_n"]),
                die_gap_m=max(0.,s["clamp_m"]),coolant_flow_lpm=self.auth["flow_lpm"],coolant_inlet_c=self.auth["inlet_c"])
            if th["fault"]: raise RuntimeError(f'Shot interlock tripped: {th["fault"]}; {s}')
        else:
            th=self.model.snapshot()
            th["state"]="DOSING" if self.dose.poured else "AWAITING_CHARGE"
            th["mass_in_sleeve_kg"]=self.model.charge_kg*self.dose.poured/self.dose.target
        th["mass_in_doser_kg"]=max(0.,self.model.charge_kg*(1.-self.dose.poured/self.dose.target))
        self.previous=th
        return {"t":round(self.t,6),"phase":self.phase,"mechanical":s,"thermal":th,
                "dosing":{"delivered_m3":self.dose.poured,"target_m3":self.dose.target,
                          "flow_m3_s":self.dose.rate,"guard_position_m":self.dose.door}}
