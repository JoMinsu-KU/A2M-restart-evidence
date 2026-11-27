"""Capture an exchanged pair of meters on the existing Isaac cell and publish two blinded records."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import traceback
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control import aas
from control.cooling import CoolingRun, DEFAULT_DURATION, TARGET, timestamp


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    os.replace(tmp, path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def registered_configuration():
    path = ROOT/"assets/aas/cell.json"
    env = json.loads(path.read_text(encoding="utf-8-sig"))
    cooling = aas.resolve(env, aas.sm_ref(aas.COOLING_SM))
    process = aas.resolve(env, aas.sm_ref(aas.PROCESS_SM))
    review = aas.child(process, "ReviewPolicy")
    relation_ids, meters = [], {}
    for relation in cooling["submodelElements"]:
        if relation["modelType"] == "RelationshipElement" and relation["idShort"].startswith("Measures_"):
            branch = aas.resolve(env,relation["second"])["idShort"]
            meters[branch] = aas.resolve(env,relation["first"])["idShort"]
            relation_ids.append(relation["idShort"])
    if set(meters) != {"C01","C02"} or len(set(meters.values())) != 2:
        raise ValueError("Expected two independent meter assignments in the asset registry")
    policy = {"min_flow_lpm":float(aas.val(review,"LowerFlow")), "max_flow_lpm":float(aas.val(review,"UpperFlow")),
              "required_samples":int(aas.val(review,"RequiredConsecutiveSamples")),
              "max_age_s":float(aas.val(review,"MaxAgeSeconds")), "sample_interval_s":float(aas.val(review,"SampleIntervalSeconds"))}
    # Register time and revision name are fixtures on the virtual study clock.
    registry = {"id":cooling["id"],"revision":"DT-METER-01","recorded_at":timestamp(-60),"meter_by_circuit":meters}
    return registry, policy, {"file":"assets/aas/cell.json","sha256":digest(path),"relationships":relation_ids}


def capture(app, folder):
    import omni.usd
    from isaacsim.core.api import World
    from pxr import Sdf, Usd
    from process.mechanics import step_physics, solver_substeps
    from scene.cell import SENSORS, attr, sample_scene, update_instruments
    from scene.meter_inspection import MeterExchange
    private = folder/"private"
    private.mkdir(parents=True, exist_ok=True)
    base = ROOT/"cell.usda"
    original_hash = digest(base)
    tmp = private/f".meter-exchange-{uuid4().hex}.usda"
    layer = Sdf.Layer.CreateNew(str(tmp))
    layer.subLayerPaths = [Path(os.path.relpath(base,private)).as_posix()]
    layer.defaultPrim="World"; layer.timeCodesPerSecond=24; layer.startTimeCode=0; layer.endTimeCode=16*24
    layer.Save()
    ctx=omni.usd.get_context()
    if not ctx.open_stage(str(tmp)):
        raise RuntimeError("Cannot open the meter exchange layer in Isaac Sim")
    for _ in range(10): app.update()
    stage=ctx.get_stage()
    stage.SetEditTarget(stage.GetRootLayer())
    world=World(stage_units_in_meters=1.,physics_dt=1/120,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    exchange=MeterExchange(stage,private)
    registry, policy, registry_source=registered_configuration()
    original=exchange.bindings(Usd.TimeCode(0))
    if original != registry["meter_by_circuit"]:
        raise RuntimeError("As-found physical meter locations differ from the original AAS registry")
    sim=CoolingRun("partial_blockage")
    readings={serial:[] for serial in original.values()}
    physical=[]
    steps=0
    final_t=int(DEFAULT_DURATION)
    signed_bindings=None
    for sec in range(final_t+1):
        if sec:
            for _ in range(120):
                step_physics(1/120, steps/120); steps+=1
            frame=sim.advance(1)
        else:
            frame=sim.frame()
        when=Usd.TimeCode(sec*24)
        # The label C01 in the base scene's path identifies a physical meter
        # body at its *original* pose. Read its serial and its new world pose
        # independently of the declared relationship in the AAS.
        mounted=exchange.bindings(when) if sec!=1 else {}
        if sec==3:
            signed_bindings=dict(mounted)
        values={}
        for origin,path in SENSORS.items():
            sensor=stage.GetPrimAtPath(path)
            serial=sensor.GetAttribute("instrument:serial").Get()
            port=next((key for key,value in mounted.items() if value==serial),None)
            attr(sensor,"physical:installedPort",Sdf.ValueTypeNames.String,port or "",when)
            if port is None:
                values[origin]={"flow_lpm":None,"inlet_c":None,"outlet_c":None,"sensor_valid":False,"observed_at":None}
            else:
                values[origin]=frame["circuits"][port]
        observed_frame={**frame,"circuits":values}
        update_instruments(stage,observed_frame,when)
        signals=sample_scene(stage,when)
        physical.append({"sec":sec,"meter_by_port":mounted,"model_ports":frame["circuits"],"meter_slots":signals})
        for origin,path in SENSORS.items():
            signal=signals[origin]
            if signal["sensor_valid"] and signal["observed_at"]==frame["timestamp"]:
                serial=stage.GetPrimAtPath(path).GetAttribute("instrument:serial").Get()
                readings[serial].append({"id":f"R-{serial}-{sec:02}","serial":serial,"observed_at":signal["observed_at"],
                                         "valid":True,"flow_lpm":signal["flow_lpm"],
                                         "inlet_c":signal["inlet_c"],"outlet_c":signal["outlet_c"]})
    installed = exchange.bindings(Usd.TimeCode(final_t*24))
    if (signed_bindings!=installed or any(installed[c]==original[c] for c in original)
            or len(readings[installed[TARGET]]) != 13 or steps!=1920):
        raise RuntimeError("The recorded exchange or circulation test is incomplete")
    for port, serial in installed.items():
        expected_flow = 1. if port==TARGET else 2.
        if [r["flow_lpm"] for r in readings[serial][-3:]] != [expected_flow]*3:
            raise RuntimeError(f"Unexpected final flow for {serial} at {port}")
    # Default time opens as a completed installation. The time samples retain
    # commissioning, the manual exchange and the following circulation test.
    update_instruments(stage,observed_frame)
    for origin,path in SENSORS.items():
        prim=stage.GetPrimAtPath(path)
        port=next(c for c,sn in installed.items() if sn==prim.GetAttribute("instrument:serial").Get())
        attr(prim,"physical:installedPort",Sdf.ValueTypeNames.String,port)
    stage.GetRootLayer().Save()
    world.stop()
    overlay=private/"meter-exchange.usda"
    os.replace(tmp,overlay)
    if digest(base)!=original_hash:
        raise RuntimeError("The original cell changed during the run")
    if solver_substeps(1/120)!=1:
        raise RuntimeError("Unexpected physics integration rate")
    write(private/"acquisition.json",{
        "scope":"One physical run, two document releases. The independent variable is availability of the final installation record.",
        "engine":"NVIDIA Isaac Sim 4.5; branch flows from the existing reduced-order model, no CFD.",
        "manual_exchange":"Kinematic service motion of the existing meter body, transmitter, nameplate and LCD. The physical branch is read from the seated meter's USD world-space bounding box.",
        "simulation_clock":"Virtual UTC for the experiment, not a factory event.",
        "base_stage_sha256":original_hash,"overlay_sha256":digest(overlay),"registered_aas":registry_source,
        "sdk_steps":steps,"physics_hz":120,"initial":original,"installed":installed,"samples":physical})
    order={"id":"WO-DT-0411","target_circuit":TARGET,"completed_at":timestamp(2),"evaluated_at":timestamp(final_t),
           "handover":"작업 중 유량계를 서로 바꿔 시험. 최종 연결은 확인표 참조."}
    receipt={"id":"IR-042","work_order":order["id"],"recorded_at":timestamp(3),"signed_by":"SIM-QA-07",
             "meter_by_circuit":signed_bindings}
    snapshot={"work_order":order,"aas":registry,"policy":policy,"readings":readings,"installation_records":[]}
    truth={}
    for case, records, outcome in (("case-01",[receipt],"HOLD"),("case-02",[],"REQUEST_CHECK")):
        publish={**snapshot,"installation_records":records}
        write(folder/case/"snapshot.json",publish)
        truth[case]={"expected_action":outcome,"true_meter_by_circuit":installed}
    write(private/"truth.json",truth)
    print("METER_INSPECTION_COMPLETE",steps,"steps",installed,
          {serial:series[-1]["flow_lpm"] for serial,series in readings.items()},flush=True)


def inspect_replay(app, folder):
    """Read the released USD a second time and render the before/after for the experimenter."""
    import numpy as np
    import omni.replicator.core as rep
    import omni.timeline
    import omni.usd
    from PIL import Image
    from pxr import Usd
    from scene.cell import SENSORS, sample_scene
    from scene.meter_inspection import center

    private = folder/"private"
    overlay = private/"meter-exchange.usda"
    ctx = omni.usd.get_context()
    if not ctx.open_stage(str(overlay)):
        raise RuntimeError("Unable to reopen the saved physical witness layer")
    for _ in range(8):
        app.update()
    stage=ctx.get_stage()
    stage.SetEditTarget(stage.GetSessionLayer())
    initial={slot:center(stage,path,Usd.TimeCode(0)) for slot,path in SENSORS.items()}
    for slot,path in SENSORS.items():
        end_pos=center(stage,path,Usd.TimeCode(384))
        other=next(c for c in initial if c!=slot)
        if (end_pos-initial[other]).GetLength()>.001:
            raise RuntimeError("Stored world-space geometry did not exchange physical mounts")
    timeline=omni.timeline.get_timeline_interface()
    timeline.stop()
    rep.orchestrator.set_capture_on_play(False)
    rp=rep.create.render_product("/World/Cameras/MeterInspection",(1280,720))
    rgb=rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
    rgb.attach(rp)
    try:
        for sec,path in ((0,private/"before-exchange.jpg"),(16,private/"after-exchange.jpg")):
            timeline.set_current_time(sec)
            app.update()
            for _ in range(8):
                rep.orchestrator.step(rt_subframes=3,delta_time=0.,pause_timeline=True)
            if abs(timeline.get_current_time()-sec)>1/24:
                raise ValueError("Renderer no longer matches the witness time stamp")
            pixels=rgb.get_data()
            if isinstance(pixels,dict):
                pixels=pixels["data"]
            im=np.asarray(pixels,dtype=np.uint8)
            if im.shape[:2]!=(720,1280) or not im.std()>2:
                raise ValueError("Missing RTX output")
            Image.fromarray(im[:,:,:3]).save(path,quality=94)
        expected={"C01":1., "C02":2.}
        results=sample_scene(stage,Usd.TimeCode(384))
        if any(results[slot]["flow_lpm"]!=flow for slot,flow in expected.items()):
            raise ValueError("Persisted serial readings differ from the observed run")
    finally:
        rgb.detach(rp); rp.destroy()
    print("METER_INSPECTION_REPLAY_VERIFIED",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT/"evidence/meter-inspection/cases")
    parser.add_argument("--preview-only",action="store_true",help="Reopen the saved layer and render the mounted serials")
    args=parser.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":720,"height":405,
                       "extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false",
                                     "--/crashreporter/enabled=false"]})
    try:
        if not args.preview_only:
            capture(app,args.out.resolve())
        inspect_replay(app,args.out.resolve())
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(1)
    app.close()
