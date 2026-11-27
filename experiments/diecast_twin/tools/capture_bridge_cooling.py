"""Acquire a healthy C02 circulation test after physically swapping the meter bodies."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from control.cooling import CoolingRun
from tools.capture_meter_inspection import digest, registered_configuration, write

OUTPUT = ROOT / "evidence/bridge/sim/native_cooling"


def capture(app, folder):
    import omni.usd
    from isaacsim.core.api import World
    from pxr import Sdf, Usd
    from process.mechanics import step_physics
    from scene.cell import SENSORS, attr, sample_scene, update_instruments
    from scene.meter_inspection import MeterExchange

    folder.mkdir(parents=True, exist_ok=True)
    base = ROOT / "cell.usda"
    baseline_hash = digest(base)
    overlay = folder / "meter-exchange-healthy.usda"
    layer = Sdf.Layer.CreateNew(str(overlay)) if not overlay.exists() else Sdf.Layer.FindOrOpen(str(overlay))
    if not layer:
        raise RuntimeError("Could not create the healthy exchange witness layer")
    layer.Clear()
    layer.subLayerPaths = [Path(os.path.relpath(base, folder)).as_posix()]
    layer.defaultPrim = "World"
    layer.timeCodesPerSecond, layer.startTimeCode, layer.endTimeCode = 24, 0, 384
    layer.Save()
    ctx = omni.usd.get_context()
    if not ctx.open_stage(str(overlay)):
        raise RuntimeError("Cannot open the healthy exchange stage")
    for _ in range(10):
        app.update()
    stage = ctx.get_stage()
    stage.SetEditTarget(stage.GetRootLayer())
    world = World(stage_units_in_meters=1., physics_dt=1/120, rendering_dt=1/24, physics_prim_path="/World/Physics")
    world.reset()
    exchange = MeterExchange(stage, folder)
    registry, policy, registry_source = registered_configuration()
    before = exchange.bindings(Usd.TimeCode(0))
    if before != registry["meter_by_circuit"]:
        raise RuntimeError("Original meter positions did not match the AAS")
    run = CoolingRun("normal")
    samples = []
    for second in range(17):
        if second:
            for step in range((second - 1) * 120, second * 120):
                step_physics(1/120, step/120)
            run.advance(1)
        frame = run.frame()
        time_code = Usd.TimeCode(second * 24)
        mounted = {} if second == 1 else exchange.bindings(time_code)
        readings = {}
        for origin, path in SENSORS.items():
            sensor = stage.GetPrimAtPath(path)
            serial = sensor.GetAttribute("instrument:serial").Get()
            port = next((key for key, value in mounted.items() if value == serial), None)
            attr(sensor, "physical:installedPort", Sdf.ValueTypeNames.String, port or "", time_code)
            if port is None:
                readings[origin] = dict.fromkeys(("flow_lpm", "inlet_c", "outlet_c", "observed_at"))
                readings[origin]["sensor_valid"] = False
            else:
                readings[origin] = frame["circuits"][port]
        current_frame = {**frame, "circuits": readings}
        update_instruments(stage, current_frame, time_code)
        signals = sample_scene(stage, time_code)
        samples.append({"sec": second, "meter_by_port": mounted, "model_ports": frame["circuits"], "meter_slots": signals})
    after = exchange.bindings(Usd.TimeCode(384))
    if after != {"C01": before["C02"], "C02": before["C01"]}:
        raise RuntimeError("The two bodies did not arrive at the opposite physical ports")
    if any(row["meter_by_port"] != after or any(
        not x["sensor_valid"] or x["flow_lpm"] != 2. for x in row["meter_slots"].values()
    ) for row in samples[-3:]):
        raise RuntimeError("Healthy final three-sample commissioning readback was incomplete")
    update_instruments(stage, current_frame)
    stage.GetRootLayer().Save()
    world.stop()
    if digest(base) != baseline_hash:
        raise RuntimeError("Original cooling cell changed")
    write(folder / "acquisition.json", {
        "source": "Isaac Sim 4.5 USD instrument readback driven by the reduced-order cooling model",
        "operating_condition": "healthy circulation after two physically seated meter relocations",
        "simulation_clock": "virtual seconds since capture start",
        "base_stage_sha256": baseline_hash, "overlay_sha256": digest(overlay),
        "registered_aas": registry_source, "policy": policy, "initial": before, "installed": after,
        "sdk_steps": 1920, "physics_hz": 120, "samples": samples,
    })
    print("BRIDGE_HEALTHY_EXCHANGE_CAPTURED", after, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    options = parser.parse_args()
    sys.argv = sys.argv[:1]
    from isaacsim import SimulationApp
    app = SimulationApp({
        "headless": True, "multi_gpu": False, "width": 720, "height": 405,
        "extra_args": ["--/app/vulkan=false", "--/app/extensions/registryEnabled=false", "--/crashreporter/enabled=false"],
    })
    try:
        capture(app, options.out.resolve())
    finally:
        app.close()
