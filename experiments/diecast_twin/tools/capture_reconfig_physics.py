"""Acquire real constrained-body, spring-load-cell and contact readbacks in Isaac Sim."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from process.reconfig_physics import AREA_FORCE_N_PER_BAR, DURATION, MIN_FORCE_N, Network, OUTPUT_HZ, WINDOW, drive, metrics, simulate


def save(path,payload):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_name("."+path.name+".part")
    temp.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    os.replace(temp,path)


def sweep():
    cases = {}
    def add(key, cause, **kw):
        cases[key] = {"cause":cause,"remedy":"none","probe_target":None,"hz":240,"source_scale":1.,
                      "load_scale":1.,"spare_phase":0,**kw}
    add("normal_original","normal")
    add("normal_replacement","normal",spare_phase=1)
    for cause in ("stuck","overlap"):
        add(cause,cause)
        for action in ("service_valve","retime_load","service_spare","retime_spare"):
            add(cause+"_"+action,cause,remedy=action)
        add(cause+"_close_active",cause,probe_target="active")
        add(cause+"_close_spare",cause,probe_target="spare",spare_phase=1)
        add(cause+"_counterphase",cause,spare_phase=1)
        for which in ("active","spare"):
            add(cause+"_challenge_"+which,cause,challenge_target=which,challenge_pattern=(0,1,0,1))
    for hz in (120,480):
        add("stuck_hz"+str(hz),"stuck",hz=hz)
    for load,source in ((.92,1.08),(1.08,.92)):
        add("overlap_stress_"+("high" if load>1 else "low"),"overlap",load_scale=load,source_scale=source)
    for cause in ("normal","stuck","overlap"):
        variant={"spare_phase":1,"source_scale":.97,"load_scale":1.02}
        add(cause+"_benchmark_v1",cause,**variant)
        if cause!="normal":
            for action in ("service_valve","retime_load","service_spare","retime_spare"):
                add(cause+"_"+action+"_benchmark_v1",cause,remedy=action,**variant)
            for which in ("active","spare"):
                add(cause+"_close_"+which+"_benchmark_v1",cause,probe_target=which,**variant)
    for key,profile,cause,bits,target in challenge_grid():
        if key not in cases:
            add(key,cause,source_scale=.97 if profile else 1.,load_scale=1.02 if profile else 1.,
                spare_phase=0,challenge_target=target,challenge_pattern=tuple(int(q) for q in bits))
    return cases


def challenge_grid():
    for cause in ("normal","stuck","overlap"):
        for profile in (0,1):
            for bits in ("0101","1010"):
                for target in ("active","spare"):
                    # Reuse the four original independent PhysX challenge acquisitions.
                    if cause in ("stuck","overlap") and profile==0 and bits=="0101":
                        key=f"{cause}_challenge_{target}"
                    else:
                        key=f"challenge_{cause}_v{profile}_{bits}_{target}"
                    yield key,profile,cause,bits,target


def index_challenge(out):
    index=[]
    for key,profile,cause,bits,target in challenge_grid():
        source=out/(key+".json")
        rec=json.loads(source.read_text(encoding="utf-8"))
        cfg,rows=rec["config"],rec["samples"]
        if (cfg["source_scale"]!=(.97 if profile else 1.) or cfg["load_scale"]!=(1.02 if profile else 1.)
                or cfg["spare_phase"]!=0 or cfg["cause"]!=cause or "".join(map(str,cfg["challenge_pattern"]))!=bits
                or cfg["challenge_target"]!=target or len(rows)!=201):
            raise ValueError("Native challenge record metadata mismatch: "+key)
        test=[rows[int(t*20)] for t in (5.15,5.65,6.15,6.65)]
        field="aux_command" if target=="active" else "spare_command"
        if [int(r[field]) for r in test]!=list(map(int,bits)):
            raise ValueError("Addressed coil did not receive the recorded PLC pattern")
        index.append({"trial":key,"physical_cause":cause,"profile":profile,"coil_target":target,"pattern":bits,
                      "file":source.name,"sha256":sha256(source.read_bytes()).hexdigest(),
                      "observed_command":[int(r[field]) for r in test],"aux_flow_nl_min":[r["aux_nl_min"] for r in test],
                      "actual_stroke_mm":[round(r["aux_stroke_m"]*1000,5) for r in test],
                      "spare_stroke_mm":[round(r["spare_stroke_m"]*1000,5) for r in test]})
    if len(index)!=24:
        raise ValueError("Native challenge grid is incomplete")
    save(out/"challenge-grid.json",{"engine":"NVIDIA Isaac Sim PhysX, 240 Hz driven solver",
         "windows_s":[[4.75,5.25],[5.25,5.75],[5.75,6.25],[6.25,6.75]],
         "readback_sample_s":[5.15,5.65,6.15,6.65],"trials":index})


def acquire(rig,cfg,clock):
    from process.mechanics import step_physics
    hz=cfg["hz"]
    dt=1/hz
    air=Network()
    rig.reset()
    rows = []
    for settle in range(20):
        rig.set_drive(False,False,False,False,0.)
        step_physics(dt,clock)
        clock+=dt
    rig.contact_ns=0.
    rig.contact_count=0
    # Both gas and mechanical states are read at the beginning of each step; the
    # measured spool displacement controls the subsequent pneumatic mass outflow.
    for i in range(hz*DURATION+1):
        t=i/hz
        remedy=cfg["remedy"] if cfg["remedy"] not in ("service_spare","retime_spare") else "none"
        close_active=cfg["probe_target"]=="active"
        spare_phase=0 if cfg["remedy"]=="retime_spare" else cfg["spare_phase"]
        cmd,_,spare_cmd=drive(t,cfg["cause"],remedy,close_active,spare_phase,
                              cfg.get("challenge_target"),cfg.get("challenge_pattern",(0,1,0,1)))
        if cfg["probe_target"]=="spare" and 4.7<=t<6.6:
            spare_cmd=False
        locked=cfg["cause"]=="stuck" and remedy!="service_valve" and t>=3.
        body=rig.observe()
        rates=air.rates(t,body["aux_spool"],cfg["source_scale"],cfg["load_scale"])
        grip_active=rates[-1]
        piston=air.grip*AREA_FORCE_N_PER_BAR if grip_active else 0.
        if i%(hz//OUTPUT_HZ)==0:
            row=air.observe(t,rates,cmd,body["aux_spool"],spare_cmd,body["spare_spool"])
            row.update({k:round(v,8) for k,v in body.items()})
            row["contact_force_n"]=round(rig.contact_ns*OUTPUT_HZ,5)
            row["contact_reports"]=rig.contact_count
            rows.append(row)
            rig.contact_ns=0.
            rig.contact_count=0
        rig.set_drive(cmd,spare_cmd,locked,grip_active,piston)
        step_physics(dt,clock)
        clock+=dt
        air.step(dt,rates)
    proof=[r for r in rows if WINDOW[0]<=r["t_s"]<=WINDOW[1]]
    average=lambda key:sum(r[key] for r in proof)/len(proof)
    base=metrics(rows)
    return rows, {**base,"mean_physx_loadcell_n":average("loadcell_n"),"min_physx_loadcell_n":min(r["loadcell_n"] for r in proof),
              "mean_physx_contact_n":average("contact_force_n"),"contact_reports":sum(r["contact_reports"] for r in proof),
              "mean_spool_fraction":average("aux_spool"),"max_contact_loadcell_gap_n":max(abs(r["loadcell_n"]-r["contact_force_n"]) for r in proof),
              "measured_pass":all(r["loadcell_n"]>=MIN_FORCE_N for r in proof)},clock


def run(app,out,chosen):
    import omni.usd
    from isaacsim.core.api import World
    from isaacsim.core.version import get_version
    from pxr import PhysxSchema,Usd
    from process.mechanics import step_physics
    from scene.reconfig_rig import Rig,author
    out.mkdir(parents=True,exist_ok=True)
    stage_path=out/"solver.usda"
    stage=Usd.Stage.CreateNew(str(stage_path))
    author(stage,240)
    del stage
    context=omni.usd.get_context()
    if not context.open_stage(str(stage_path)):
        raise RuntimeError("Unable to open physical acquisition stage")
    for _ in range(8):app.update()
    stage=context.get_stage()
    stage.SetEditTarget(stage.GetSessionLayer())
    world=World(stage_units_in_meters=1.,physics_dt=1/240,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    phys=PhysxSchema.PhysxSceneAPI.Apply(stage.GetPrimAtPath("/World/Physics"))
    clock=0.
    for i in range(4):
        step_physics(1/240,clock)
        clock+=1/240
    rig=Rig(stage)
    cases=sweep()
    if chosen:
        cases={n:cases[n] for n in chosen}
    checks={}
    for key,cfg in cases.items():
        phys.CreateTimeStepsPerSecondAttr(cfg["hz"])
        rows,audit,clock=acquire(rig,cfg,clock)
        save(out/(key+".json"),{"config":cfg,"physics":audit,"samples":rows})
        checks[key]=audit
        print("PHYSX_PROOF",key,audit,flush=True)
        if (audit["contact_reports"]==0 or audit["max_residual_nl"]>1e-8
                or abs(audit["mean_physx_loadcell_n"]-audit["mean_force_n"])>2.
                or audit["max_contact_loadcell_gap_n"]>3.):
            raise RuntimeError("Contact or mass-balance audit failed for "+key)
    if not chosen:
        for cause,correct,wrong in (("stuck","service_valve","retime_load"),("overlap","retime_load","service_valve")):
            if (checks[cause]["measured_pass"] or not checks[cause+"_"+correct]["measured_pass"] or checks[cause+"_"+wrong]["measured_pass"]
                  or checks[cause+"_service_spare"]["measured_pass"]):
                raise RuntimeError("Crossed virtual intervention audit failed")
        convergence={str(hz):checks["stuck" if hz==240 else "stuck_hz"+str(hz)]["mean_physx_loadcell_n"] for hz in (120,240,480)}
        if abs(convergence["240"]-convergence["480"])>.4:
            raise RuntimeError("Timestep refinement failed")
        save(out/"physics-audit.json",{"engine":"NVIDIA Isaac Sim PhysX CPU, time-synchronized pneumatic loop",
            "isaac_version":list(get_version()),"proof_window_s":WINDOW,"proof_threshold_n":MIN_FORCE_N,
            "pressure_unit":"bar gauge (100 kPa/bar)","sample_hz":OUTPUT_HZ,"convergence_loadcell_n":convergence,
            "reference_reduced_order":{c:metrics(simulate(c)) for c in ("normal","stuck","overlap")},"cases":checks})
    elif (out/"physics-audit.json").is_file():
        report=json.loads((out/"physics-audit.json").read_text(encoding="utf-8"))
        report["cases"].update(checks)
        save(out/"physics-audit.json",report)
    world.stop()
    print("RECONFIG_PHYSICS_COMPLETE",len(cases),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=ROOT/"evidence/reconfiguration/physics")
    p.add_argument("--case",action="append",choices=list(sweep()))
    p.add_argument("--benchmark-extension",action="store_true",help="Acquire both rotated spare timing controls and every v1 case")
    p.add_argument("--challenge-grid",action="store_true",help="Complete all 24 independent coil challenges, reusing four existing native files")
    args=p.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"extra_args":["--/app/vulkan=false",
        "--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        chosen=([key for key in sweep() if key.endswith("_benchmark_v1") or key.endswith("_retime_spare")]
                if args.benchmark_extension else args.case)
        if args.challenge_grid:
            chosen=[key for key,*_ in challenge_grid() if key.startswith("challenge_") or not (args.out/(key+".json")).exists()]
        run(app,args.out.resolve(),chosen)
        if args.challenge_grid or not chosen:
            index_challenge(args.out.resolve())
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        sys.stdout.flush()
        os._exit(1)
    app.close()
