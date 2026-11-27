"""Independent development fixtures on the actual A2M-DI stdio MCP endpoint."""
import copy
import hashlib
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import sys
import tempfile
import threading

from native_contract import canonical, signature
from native_study import jsonfile

ROOT=Path(__file__).resolve().parents[1]


def assess_current_read(records, prefix=0):
    """Current same-channel read must be from the commissioned steady-state
    interval and the fresh subwindow. An authenticated older reading is retained
    but does not meet that requirement. Times use the experiment simulation clock.
    """
    offset=2*prefix
    times=[t-offset for t,_ in records["observations"]]
    if records["channel"]!="tag_flow_lpm" or records["unit"]!="L/min":
        return "different_instrument"
    if not times or not all(1.0<t<=1.5+1e-8 for t in times):
        return "different_operating_phase"
    if len(times)!=25 or any(abs(t-(1.26+i*.01))>1e-6 for i,t in enumerate(times)):
        return "same_phase_outside_required_current_window"
    return "sufficient_time_and_scope"


class Client:
    def __init__(self, folder, observation):
        self.path=folder/"episode.json"
        self.path.write_bytes(canonical(observation))
        self.proc=subprocess.Popen([sys.executable,"-I","-B",str(folder/"launch.py"),
                                  str(self.path)],cwd=folder,stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.lines=Queue()
        self.reader=threading.Thread(target=self._read,daemon=True)
        self.reader.start()
        self.seq=0

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))

    def request(self, method, params):
        self.seq+=1
        self.proc.stdin.write(canonical({"id":self.seq,"jsonrpc":"2.0","method":method,"params":params})+b"\n")
        self.proc.stdin.flush()
        reply=self.lines.get(timeout=10)
        assert reply["id"]==self.seq
        return reply

    def call(self, tool, args):
        return self.request("tools/call",{"name":tool,"arguments":args})["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.reader.join(timeout=2)
        message=self.proc.stderr.read()
        assert self.proc.returncode==0,message


def decoded(result):
    assert not result["isError"],result
    payload=json.loads(result["content"][0]["text"])
    assert payload["public_content_sha256"]==signature(payload["data"])
    return payload


def run():
    selected=json.loads((ROOT/"physics"/"observations"/"dev"/"b9157bd067985dff2588.json").read_bytes())
    records={}
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        (base/"tools").mkdir()
        (base/"finite").mkdir()
        for f in ("native_contract.py","policies.py"):
            shutil.copyfile(ROOT/"finite"/f,base/"finite"/f)
        shutil.copyfile(ROOT/"tools"/"measurements.py",base/"tools"/"measurements.py")
        # A failing access audit would terminate the server. Both source and
        # raw episode have been copied to the temporary tree. The original
        # study's physics and finite-record directories are inaccessible.
        (base/"launch.py").write_text(
            "import os, runpy, sys\nfrom pathlib import Path\n"
            f"blocked = {str(ROOT.resolve()).lower()!r}\n"
            "def watch(name, args):\n"
            "    if name=='open' and isinstance(args[0],(str,bytes)):\n"
            "        path=os.path.realpath(os.fsdecode(args[0])).lower()\n"
            "        if path==blocked or path.startswith(blocked+os.sep):\n"
            "            raise RuntimeError('attempt to access original study files')\n"
            "sys.addaudithook(watch)\n"
            "server=Path(__file__).parent/'tools'/'measurements.py'\n"
            "sys.argv=[str(server),'--observation',sys.argv[1],'--family','F1']\n"
            "runpy.run_path(str(server),run_name='__main__')\n",encoding="utf8")
        for label,source in (("current","fresh_core"),("wrong_phase","fork_fresh"),("stale","passive")):
            obs=copy.deepcopy(selected)
            obs["fresh_core"]=copy.deepcopy(selected[source])
            cli=Client(base,obs)
            try:
                hello=cli.request("initialize",{"protocolVersion":"2025-03-26","capabilities":{},
                        "clientInfo":{"name":"public-evidence-fixtures","version":"1"}})["result"]
                assert hello["protocolVersion"]=="2025-03-26"
                tools=cli.request("tools/list",{})["result"]["tools"]
                assert {t["name"] for t in tools}>={"check_available_processes","get_submodels","fresh_read"}
                # Incomplete transport frame receives no response. This deadline
                # tests client bookkeeping, not service latency or API uptime.
                packet=canonical({"id":200,"jsonrpc":"2.0","method":"tools/call",
                                "params":{"name":"fresh_read","arguments":{"request_id":"idempotent-fresh"}}})
                cli.proc.stdin.write(packet)
                cli.proc.stdin.flush()
                try:cli.lines.get(timeout=.12)
                except Empty:time_status="transport_timeout"
                else:raise AssertionError("incomplete MCP frame unexpectedly produced a response")
                cli.proc.stdin.write(b"\n")
                cli.proc.stdin.flush()
                actual=decoded(cli.lines.get(timeout=5)["result"])
                repeat=decoded(cli.call("fresh_read",{"request_id":"idempotent-fresh"}))
                assert repeat==actual
                conflict=cli.call("read",{"request_id":"idempotent-fresh"})
                malformed=cli.call("read",{"request_id":17})
                assert malformed["isError"] and conflict["isError"]
                probe=decoded(cli.call("target_port_pulse",{"request_id":"one-physical-test"}))
                probe_again=decoded(cli.call("target_port_pulse",{"request_id":"one-physical-test"}))
                assert probe==probe_again
                records[label]={"qualification":assess_current_read(actual["data"]),"raw":actual["data"],
                                "valid_protocol_reply":True,"stale_or_wrong_observation_was_visible":label!="current",
                                "idempotent_probe_reply":probe["public_content_sha256"],
                                "conflicting_id_rejected":conflict["isError"],
                                "bad_argument_rejected":malformed["isError"],"timeout":time_status}
            finally:cli.close()
    assert [records[k]["qualification"] for k in ("current","wrong_phase","stale")]==[
        "sufficient_time_and_scope","different_operating_phase","same_phase_outside_required_current_window"]
    summary={"schema":1,"sample":"development configured F1; same stored tag and family in all three conditions",
             "transport":"MCP JSON-RPC 2.0 over OS pipes, 2025-03-26; real subprocess",
             "repository_hash":hashlib.sha256((ROOT/"tools"/"measurements.py").read_bytes()).hexdigest(),
             "fixture_codes":["T02","T03","T12","T13","T19"],
             "scope":"independent evidence-qualification audit. The operator can see all real recordings. No live model or plant intervention.",
             "records":records}
    jsonfile(ROOT/"finite"/"native_records"/"mcp_evidence_fixture.json",summary)
    print("T02 T03 T12 T13 T19 passed on isolated stdio MCP endpoint")


if __name__=="__main__":run()
