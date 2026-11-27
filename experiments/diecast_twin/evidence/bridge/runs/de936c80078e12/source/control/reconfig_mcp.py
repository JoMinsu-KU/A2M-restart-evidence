"""Register AAS-declared inspection operations on the project's real stdio MCP server."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile

from .client import BlockingStdioClient
from .reconfig_aas import CONFIGS, PROCESS, WINDOW, discover
from .server import serve, tool_list


def digest(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def channel_bindings(config):
    """Private bench wiring. Kept out of AAS discovery data and policy inputs."""
    if config not in CONFIGS:
        raise ValueError("Unknown bench wiring")
    # Separate commissioning/IO ledger. Do not infer wiring from AAS role or installed serial.
    regular = {"read_e36c": "aux_nl_min", "read_a527": "header_bar",
               "read_b491": "grip_bar", "read_d604": "grip_force_n"}
    if config == "original":
        return dict(regular, read_c83a="aux_command", read_b62f="aux_spool",
                    read_d19e="spare_command", read_a940="spare_spool")
    regular.update(read_c83a="spare_command", read_b62f="spare_spool", read_d19e="aux_command")
    if config == "replacement_without_position":
        regular["read_c592"] = "aux_command"
    else:
        regular["read_a940"] = "aux_spool"
    return regular


class ReconfigRepository:
    def __init__(self, env, config, rows):
        self.env = env
        self.catalogue = discover(env)
        self.wiring = channel_bindings(config)
        if self.catalogue["operations"].keys() != self.wiring.keys():
            raise ValueError("Public endpoint inventory and bench wiring disagree")
        self.rows = rows
        self.receipts = []
        self.snapshot_digest = digest(env)

    def tool_list(self):
        available = [t for t in tool_list() if t["name"] in ("check_available_processes", "get_submodels")]
        for name, meta in self.catalogue["operations"].items():
            available.append({"name": name,
                "description": f"Read {meta['asset']} {meta['role']} in {meta['unit']} over the commissioning window.",
                "inputSchema": meta["input_schema"]})
        return available

    def call(self, name, args=None):
        args = {} if args is None else args
        if name == "check_available_processes" and args == {}:
            process = next(s for s in self.env["assetAdministrationShells"] if s["idShort"] == PROCESS)
            return {"available": [{"aas_name": PROCESS, "id": process["id"]}], "unavailable": []}
        if name == "get_submodels" and args in ({"value": PROCESS}, {"process_name": PROCESS}):
            return {"process": PROCESS, "environment": self.env, "discovery": self.catalogue,
                    "snapshot_sha256": self.snapshot_digest}
        if name not in self.wiring:
            raise ValueError("Unregistered operation or invalid discovery arguments")
        if args != {} and (not isinstance(args, dict) or set(args) != {"start_s", "end_s"} or
                           any(type(v) not in (int, float) for v in args.values()) or
                           (args["start_s"], args["end_s"]) != WINDOW):
            raise ValueError("Expected the closed 5.0 to 6.0 s commissioning window")
        channel = self.wiring[name]
        samples = [(r["t_s"], float(r[channel])) for r in self.rows if WINDOW[0] <= r["t_s"] <= WINDOW[1]]
        expected = [round(WINDOW[0] + step / 20, 4) for step in range(21)]
        if [t for t, _ in samples] != expected or not all(math.isfinite(y) for _, y in samples):
            raise ValueError("Incomplete, duplicate, or nonfinite 20 Hz physical observation")
        # A V41 position transducer reports percentage travel. This is a converter
        # on the real simulated device channel, independent of a client's AAS parsing.
        scale = 100. if name == "read_a940" else 1.
        observed = [(t, y * scale) for t, y in samples]
        meta = self.catalogue["operations"][name]
        receipt = {**{k: v for k, v in meta.items() if k != "input_schema"},
                   "window_s": list(WINDOW), "mean": sum(y for _, y in observed) / len(observed),
                   "samples": len(observed), "observations_sha256": digest(observed),
                   "snapshot_sha256": self.snapshot_digest}
        receipt["receipt_id"] = digest(receipt)
        self.receipts.append(receipt)
        return receipt.copy()


class ReconfigTransport:
    """Synchronous discovery and invocation through the existing A2M/MCP OS-pipe client."""
    def __init__(self, env_path, config, rows):
        self.env_path = Path(env_path).resolve()
        self.config = config
        self.rows = rows
        self.receipts = []

    def __enter__(self):
        self._scratch = tempfile.NamedTemporaryFile(mode="w", prefix=".private-trace-", suffix=".json",
            dir=self.env_path.parent, encoding="utf-8", delete=False)
        trace = Path(self._scratch.name)
        try:
            with self._scratch as output:
                json.dump(self.rows, output, allow_nan=False)
            self.client = BlockingStdioClient(self.env_path, server_module="control.reconfig_mcp",
                server_options=("--config", self.config, "--trace", str(trace)))
            self.client.__enter__()
            self.catalog = self.client.catalog
        except BaseException:
            trace.unlink(missing_ok=True)
            raise
        return self

    def call(self, name, args=None):
        args = {} if args is None else args
        result = self.client.call(name, args)
        self.receipts.append({"transport": "MCP stdio", "jsonrpc_id": self.client.sequence,
            "method": "tools/call", "name": name, "arguments": args, "result_sha256": digest(result),
            "receipt_id": result.get("receipt_id")})
        return result

    def __exit__(self, *exc):
        try:
            return self.client.__exit__(*exc)
        finally:
            Path(self._scratch.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", type=Path, required=True)
    parser.add_argument("--config", choices=CONFIGS, required=True)
    parser.add_argument("--trace", type=Path, required=True)
    opts = parser.parse_args()
    serve(ReconfigRepository(json.loads(opts.aas.read_bytes()), opts.config, json.loads(opts.trace.read_bytes())))
