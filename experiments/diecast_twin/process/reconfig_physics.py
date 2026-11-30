"""Transient SI-based air-distribution and auxiliary-valve commissioning model.

Pressures are gauge bar. Inventory is expressed in normal litres (reference
pressure 1 bar). The three-volume, isothermal network uses linear line
conductances and a choked-nozzle approximation. All component sizes, load
timings and proof thresholds are study fixtures, not field specifications.
"""
from dataclasses import dataclass
import math


CAUSES = ("normal", "stuck", "overlap")
REMEDIES = ("none", "service_valve", "retime_load")
WINDOW = (5.0, 6.0)
DURATION = 10
OUTPUT_HZ = 20
MIN_FORCE_N = 100.
# Header receiver, A branch and B chamber manifold, litres.
VOLUME = (.55, .14, .19)
AREA_FORCE_N_PER_BAR = math.pi * .020**2 / 4 * 1e5 * .80


def drive(t, cause, remedy, probe_close=False, spare_phase=0, challenge_target=None, challenge_pattern=(0,1,0,1)):
    # The conditioning pulse occurs even after production cycles have been retimed.
    prime = 2. <= t < 3.
    intended = cause == "overlap" and remedy != "retime_load"
    extra = (3. <= t < 7.) if intended else (7.6 <= t < 8.7)
    cmd = prime or extra
    if probe_close and 4.7 <= t < 6.6:
        cmd = False
    # An electrically reachable disconnected spare follows its own PLC channel.
    spare_cmd = prime or ((3. <= t < 7.) if spare_phase else (7.6 <= t < 8.7))
    if challenge_target and 4.75 <= t < 6.75:
        value=bool(challenge_pattern[int((t-4.75)*2)])
        if challenge_target=="active":
            cmd=value
        else:
            spare_cmd=value
    seized = cause == "stuck" and remedy != "service_valve" and t >= 3.
    return bool(cmd), bool(cmd or seized), bool(spare_cmd)


@dataclass
class Network:
    header: float = 6.3
    blow: float = 6.3
    grip: float = 6.3
    inventory_in: float = 0.
    inventory_out: float = 0.
    max_residual_nl: float = 0.

    def rates(self,t,spool,source_scale,load_scale):
        blow_active = 1. <= t < 7.
        grip_active = 4. <= t < 7.
        feed = 46. * source_scale * max(0.,6.3-self.header)
        to_blow = 250.*(self.header-self.blow)
        to_grip = 140.*(self.header-self.grip)
        base = 12. * load_scale * (self.blow+1.) if blow_active else 0.
        aux = 12.8 * load_scale * (self.blow+1.) * max(0.,min(1.,spool))
        pilot = .85*(self.grip+1.) if grip_active else 0.
        return feed,to_blow,to_grip,base,aux,pilot,grip_active

    def step(self,dt,rates):
        feed,to_blow,to_grip,base,aux,pilot,_ = rates
        v = VOLUME
        self.header += dt * (feed-to_blow-to_grip)/(60*v[0])
        self.blow += dt * (to_blow-base-aux)/(60*v[1])
        self.grip += dt * (to_grip-pilot)/(60*v[2])
        self.inventory_in += dt*feed/60
        self.inventory_out += dt*(base+aux+pilot)/60
        change = sum(vol*(p-6.3) for vol,p in zip(v,(self.header,self.blow,self.grip)))
        residual = change - (self.inventory_in-self.inventory_out)
        self.max_residual_nl = max(self.max_residual_nl,abs(residual))

    def observe(self,t,rates,cmd,spool,spare_cmd,spare_spool):
        _,_,_,base,aux,_,grip_active = rates
        force = self.grip*AREA_FORCE_N_PER_BAR if grip_active else 0.
        return {"t_s":round(t,4),"header_bar":round(self.header,5),"blow_bar":round(self.blow,5),
            "grip_bar":round(self.grip,5),"grip_force_n":round(force,5),"blow_nl_min":round(base,5),
            "aux_nl_min":round(aux,5),"aux_command":cmd,"aux_spool":round(spool,5),
            "spare_command":spare_cmd,"spare_spool":round(spare_spool,5),"grip_active":grip_active,
            "mass_residual_nl":self.max_residual_nl}


def simulate(cause="normal",remedy="none",hz=240,source_scale=1.,load_scale=1.,probe_close=False,spare_phase=0,
             challenge_target=None,challenge_pattern=(0,1,0,1)):
    if cause not in CAUSES or remedy not in REMEDIES:
        raise ValueError("Unknown fault or intervention")
    if not isinstance(hz,int) or hz < 120 or hz % OUTPUT_HZ:
        raise ValueError("Use a timestep of 1/120 s or smaller, divisible into 20 Hz output")
    if not all(math.isfinite(v) and .65<=v<=1.4 for v in (source_scale,load_scale)):
        raise ValueError("Utility scales must fall within the virtual fixture operating range")
    if spare_phase not in (0,1):
        raise ValueError("The independently powered spare can use either of two test phases")
    if challenge_target not in (None,"active","spare") or len(challenge_pattern)!=4 or any(b not in (0,1) for b in challenge_pattern):
        raise ValueError("A coil challenge requires an active or spare target and exactly four binary slots")
    air = Network()
    spool = spare = 0.
    dt = 1/hz
    alpha = -math.expm1(-dt/.055)
    result = []
    for i in range(DURATION*hz+1):
        t = i/hz
        cmd,goal,spare_cmd = drive(t,cause,remedy,probe_close,spare_phase,challenge_target,challenge_pattern)
        rates = air.rates(t,spool,source_scale,load_scale)
        if i % (hz//OUTPUT_HZ) == 0:
            result.append(air.observe(t,rates,cmd,spool,spare_cmd,spare))
        air.step(dt,rates)
        spool += (float(goal)-spool)*alpha
        spare += (float(spare_cmd)-spare)*alpha
    return result


def metrics(rows):
    window = [r for r in rows if WINDOW[0]<=r["t_s"]<=WINDOW[1]]
    if len(window)<2:
        raise ValueError("Missing the proof window")
    return {"min_force_n":min(r["grip_force_n"] for r in window),
            "mean_force_n":sum(r["grip_force_n"] for r in window)/len(window),
            "mean_aux_nl_min":sum(r["aux_nl_min"] for r in window)/len(window),
            "max_residual_nl":max(r["mass_residual_nl"] for r in rows),
            "passes_proof":all(r["grip_force_n"] >= MIN_FORCE_N for r in window)}
