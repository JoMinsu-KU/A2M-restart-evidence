"""Message-passing readout of the same pneumatic tests available to the other planners."""
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

import torch
from torch import nn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from process.reconfig_physics import WINDOW, simulate

OUT = ROOT / "evidence/reconfiguration/gnn"
LABELS = ("normal", "stuck", "overlap")
REMEDY = {"normal":"none", "stuck":"service_valve", "overlap":"retime_load", "unresolved":"verify_wiring"}
# Node order is for serialization. The network itself is permutation equivariant.
NODES = ("common_header", "blow_manifold_A", "aux_valve_A", "gripper_B")
ADJ = torch.tensor([[0.,1.,0.,1.], [1.,0.,1.,0.], [0.,1.,0.,0.], [1.,0.,0.,0.]])
SIGNALS = {"header_bar": (0, 6.), "flow_nl_min": (1, 70.), "command": (2, 1.),
           "position": (2, 1.), "grip_force_n": (3, 125.)}
PROTOCOL = {"seed":993027, "train_groups":72, "validation_groups":18, "test_groups":36,
            "epochs":180, "learning_rate":.007, "split_unit":"paired source/load scales, all three causes kept together",
            "acquisition":"line_load then valve_position, fallback branch_flow when direct evidence unavailable",
            "architecture":"two rounds shared-neighbour mean + node update, mean node readout, 32 hidden units",
            "features":"node role, normalized observable channels and availability mask, no config/IDs/source labels",
            "training_masks":["line only","line and command + independent position","line and command + measured flow"]}


def features(values):
    data = torch.zeros((len(NODES), len(NODES) + 2 * len(SIGNALS)))
    data[:, :len(NODES)] = torch.eye(len(NODES))
    for index, (name, (node, scale)) in enumerate(SIGNALS.items()):
        if name in values:
            data[node, len(NODES) + index] = float(values[name])/scale
            data[node, len(NODES) + len(SIGNALS) + index] = 1.
    return data


class GraphClassifier(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Linear(len(NODES) + 2 * len(SIGNALS), 32)
        self.messages = nn.ModuleList([nn.Linear(64, 32) for _ in range(2)])
        self.readout = nn.Linear(32, len(LABELS))
        self.register_buffer("adjacency", ADJ / ADJ.sum(1, keepdim=True))

    def forward(self, graph, adjacency=None):
        h = self.encoder(graph).relu()
        edges = self.adjacency if adjacency is None else adjacency
        for layer in self.messages:
            h = h + layer(torch.cat([h, edges @ h], dim=-1)).relu()
        return self.readout(h.mean(dim=-2))


def data_part(groups):
    graphs, labels, modes = [], [], []
    for supply, demand in groups:
        for label, cause in enumerate(LABELS):
            rows = [r for r in simulate(cause, source_scale=supply, load_scale=demand)
                    if WINDOW[0] <= r["t_s"] <= WINDOW[1]]
            def mean(key):
                return sum(r[key] for r in rows)/len(rows)
            line = {"grip_force_n":mean("grip_force_n"), "header_bar":mean("header_bar")}
            channels = (line, {**line, "command":mean("aux_command"), "position":mean("aux_spool")},
                        {**line, "command":mean("aux_command"), "flow_nl_min":mean("aux_nl_min")})
            for mode, values in enumerate(channels):
                graphs.append(features(values))
                labels.append(label)
                modes.append(mode)
    return torch.stack(graphs), torch.tensor(labels), torch.tensor(modes)


def train():
    OUT.mkdir(parents=True, exist_ok=True)
    seed = PROTOCOL["seed"]
    rng = random.Random(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(2)
    torch.use_deterministic_algorithms(True)
    sizes = [PROTOCOL[k] for k in ("train_groups", "validation_groups", "test_groups")]
    groups = [(round(rng.uniform(.92,1.08),6),round(rng.uniform(.93,1.07),6)) for _ in range(sum(sizes))]
    assert len(set(groups)) == len(groups)
    n,m = sizes[:2]
    splits = dict(train=groups[:n], validation=groups[n:n+m], test=groups[n+m:])
    (OUT/"protocol.json").write_text(json.dumps({**PROTOCOL, "split":splits},indent=2), encoding="utf-8")
    x,y,_ = data_part(splits["train"])
    vx,vy,_ = data_part(splits["validation"])
    net = GraphClassifier()
    opt = torch.optim.Adam(net.parameters(), lr=PROTOCOL["learning_rate"])
    best_loss, best_epoch, best = float("inf"), 0, None
    for epoch in range(PROTOCOL["epochs"]):
        for indices in torch.randperm(len(x)).split(96):
            opt.zero_grad()
            nn.functional.cross_entropy(net(x[indices]), y[indices]).backward()
            opt.step()
        with torch.no_grad():
            loss = float(nn.functional.cross_entropy(net(vx),vy))
            if loss < best_loss:
                best_loss, best_epoch = loss, epoch+1
                best = {k:v.clone() for k,v in net.state_dict().items()}
    net.load_state_dict(best)
    net.eval()
    torch.save(best, OUT/"graph-readout.pt")
    tx,ty,tm = data_part(splits["test"])
    with torch.no_grad():
        predictions = net(tx).argmax(1)
        permutation = torch.tensor([3,1,0,2])
        error = float((net(tx)-net(tx[:,permutation],net.adjacency[permutation][:,permutation])).abs().max())
    counts = {}
    for mode, name in enumerate(PROTOCOL["training_masks"]):
        truth, guesses = ty[tm==mode], predictions[tm==mode]
        counts[name] = {"n":len(truth), "correct":int((truth==guesses).sum()),
                        "confusion_true_by_predicted":[[int(((truth==i)&(guesses==j)).sum()) for j in range(3)] for i in range(3)]}
    res = {"protocol":PROTOCOL, "labels":LABELS, "best_epoch":best_epoch, "validation_loss":best_loss,
           "held_out":counts, "max_node_permutation_logit_diff":error,
           "torch_version":torch.__version__, "physics_sha256":sha256((ROOT/"process/reconfig_physics.py").read_bytes()).hexdigest()}
    (OUT/"training.json").write_text(json.dumps(res,indent=2),encoding="utf-8")
    return res


def evaluate_bindings():
    from control.reconfig_benchmark import World, case_specs, build_episode, evaluate
    torch.set_num_threads(2)
    net = GraphClassifier()
    net.load_state_dict(torch.load(OUT/"graph-readout.pt",map_location="cpu",weights_only=True))
    net.eval()
    results = []
    for spec in case_specs():
        ep = build_episode(spec)
        for binding in ("static","kg","a2m"):
            world = World(ep,binding)
            if world.brief["installation"] != "confirmed":
                probes = [world.inspect("valve_position")]
            else:
                probes = [world.inspect("line_load")]
                valve_test = "valve_position" if "valve_position" in world.brief["available_tests"] else "branch_flow"
                probes.append(world.inspect(valve_test))
            available = {}
            for receipt in probes:
                if receipt["status"] == "ok":
                    available.update(receipt["measurements"])
            probabilities = None
            if "command" in available and ("position" in available or "flow_nl_min" in available):
                with torch.no_grad():
                    probabilities = net(features(available)[None]).softmax(-1)[0].tolist()
                cause = LABELS[max(range(len(LABELS)),key=probabilities.__getitem__)]
            else:
                cause = "unresolved"
            reason = "Verify the signed installation and wired serial at AuxBlowSlot." if cause=="unresolved" else "Readout on acquired measurements"
            decision = world.finish(cause, REMEDY[cause], [r["id"] for r in probes], reason)
            results.append({"id":spec["id"], "config":spec["config"], "cause":spec["cause"], "binding":binding,
                            "input":available, "probabilities":probabilities, "decision":decision,
                            "trace":world.trace, "score":evaluate(ep,world,decision)})
    summary = {}
    for binding in ("static","kg","a2m"):
        rows = [r["score"] for r in results if r["binding"]==binding]
        summary[binding] = dict(n=len(rows), **{k:sum(r[k] for r in rows) for k in
                                     ("raw_correct","grounded_correct","wrong_target_reads")})
    (OUT/"binding-runs.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    (OUT/"binding-summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    return summary


if __name__=="__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("train","evaluate"))
    args = parser.parse_args()
    print(json.dumps(train() if args.action=="train" else evaluate_bindings(), indent=2))
