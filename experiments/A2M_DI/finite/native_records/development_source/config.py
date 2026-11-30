"""Pre-acquisition constants, split registry and measurement tolerances."""
import hashlib
import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPLITS = {"dev": 8, "pilot": 4, "id": 10, "ood": 10}
FAMILIES = ("F1", "F2", "F3")
TARGET_HZ = 100
FLOW_LIMIT = {"F1": 1.5, "F2": 1.1}
MAX_WORK_TRAVEL_MM = 2.
RESTORE_LIMITS = {"x_mm": .03, "velocity_mm_s": .2, "flow_lpm": .003,
                  "reference_x_mm": .03, "impulse_force_n": .15}
FORKS = ("counterfactual", "R0", "R1", "R2", "R3")
# All durations are specified in model seconds, primary and reference windows are fixed.
PHASES = ((1.5, "commission"), (2., "probe"), (3.5, "recover"),
          (4., "ref"), (5., "reset"), (5.75, "operate"))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def base_id(split, family, index):
    return digest(f"20261125|base|{split}|{family}|{index}")[:16]


def task_id(base, variant):
    return digest(f"20261125|task|{base}|V{variant}")[:20]


def parameters(split, family, index):
    base = base_id(split, family, index)
    rng = random.Random(int(digest("parameters|" + base), 16))
    p = {"base": base, "split": split, "family": family, "index": index,
         "ood": split == "ood", "noise_seed": int(digest("noise|" + base)[:8],16)}
    p.update(nominal=round(rng.uniform(1.97, 2.03),6),
             tau=round(rng.uniform(.16,.22),6), healthy_share=round(rng.uniform(.77,.83),6),
             k=round(rng.uniform(920,1080),4), mass=round(rng.uniform(.3,.55),6),
             gap_mm=round(rng.uniform(.30,.48),6), preload=round(rng.uniform(.94,1.07),6),
             supply_bar=round(rng.uniform(4.93,5.07),5))
    return p


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    content = json.dumps(value, ensure_ascii=False, separators=(",",":"), allow_nan=False).encode()
    import gzip
    if path.name.endswith(".gz"):
        content = gzip.compress(content,mtime=0)
    temp = path.with_suffix(path.suffix+".tmp")
    temp.write_bytes(content)
    temp.replace(path)


def load(path):
    import gzip
    raw=path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix==".gz" else raw)


def stage_phase(t,prefix=0):
    if prefix and t>=1.5-1e-9:
        end=1.5+2*prefix
        if t<end-1e-9:
            return "prefix_probe" if (round(t-1.5,9)%2)<.5 else "recover"
        t-=2*prefix
    for end,phase in PHASES:
        if t < end - 1e-9:
            return phase
    return "operate"


def force_n(p, phase, battery):
    increment={"prefix_probe":3., "probe":3. if battery else 0., "ref":.45,"operate":10.}.get(phase,0.)
    return p["preload"]+increment


def noise(p, sample, channel, amplitude):
    # Indexed bounded noise is independent of policy, world label and intervention arm.
    return amplitude * math.sin(sample * 12.9898 + (p["noise_seed"] % 104729) + channel)
