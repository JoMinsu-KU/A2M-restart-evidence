"""Cooling-circuit operator console and an exercise of its actual Kit button callbacks."""
import json
import os
from pathlib import Path
import subprocess
import time

from control.cooling import SCENARIOS
from control.review import RESTART


BASE = Path(__file__).resolve().parents[1]


def reviewer_command(folder):
    """Remove Kit's Python and DLL paths before starting the independent A2M environment."""
    exe = Path(os.environ.get("A2M_PYTHON") or Path.home() / "anaconda3/envs/manusTest/python.exe").resolve()
    checkout = os.environ.get("A2M_CHECKOUT") or str(Path.home() / "A2M")
    cmd = [str(exe), "-E", "-m", "control.evaluate", "--run", str(folder / "isaac-evidence.json"),
           "--out", str(folder)]
    if os.environ.get("DIECAST_PORTABLE") != "1":
        cmd.extend(["--upstream", checkout])
    kit_dirs = [Path(value).resolve() for key in ("ISAAC_PATH", "CARB_APP_PATH")
                if (value := os.environ.get(key))]
    env = dict(os.environ)
    for key in tuple(env):
        if key.upper().startswith(("PYTHON", "CONDA_PREFIX")) or key.upper() in {
            "ISAAC_PATH", "CARB_APP_PATH", "EXP_PATH", "VIRTUAL_ENV"}:
            del env[key]
    search = [str(exe.parent), str(exe.parent / "Library/bin"), str(exe.parent / "Scripts")]
    for entry in os.get_exec_path(env):
        if entry and not any(Path(entry).resolve().is_relative_to(kit) for kit in kit_dirs):
            search.append(entry)
    env["PATH"] = os.pathsep.join(dict.fromkeys(search))
    return cmd, env


class OperatorSession:
    def __init__(self, stage, world, out, acquire):
        self.stage, self.world, self.out, self.acquire = stage, world, out, acquire
        self.case = self.proc = self.result = self.job_log = None
        self.status = "Select a circulation test."

    def start(self, case):
        if case not in SCENARIOS:
            raise ValueError(case)
        if self.proc is not None:
            raise RuntimeError("A review is already in progress.")
        self.case, self.result = case, None
        dest = self.out / case
        self.acquire(self.stage, self.world, case, self.out)
        cmd, env = reviewer_command(dest)
        self.job_log = (dest / "operator-mcp.log").open("w", encoding="utf-8")
        try:
            self.proc = subprocess.Popen(cmd, cwd=BASE, env=env, stdout=self.job_log,
                                         stderr=subprocess.STDOUT)
        except Exception:
            self.job_log.close()
            raise
        self.status = f"{case}: reviewing the acquired sensor records through MCP."

    def poll(self):
        if self.proc is None or (code := self.proc.poll()) is None:
            return
        self.job_log.close()
        self.proc = None
        if code:
            self.status = f"MCP review failed ({code}). See operator-mcp.log."
            return
        result = json.loads((self.out / self.case / "review.json").read_text(encoding="utf-8"))
        if result["scenario"] != self.case:
            raise ValueError("The returned review belongs to a different circulation test.")
        self.result = result
        decision = result["decision"]
        self.status = f'{self.case}: {decision["action"]} | {decision["reason"]}'

    def close(self):
        if self.proc is None:
            return
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        finally:
            self.job_log.close()


class Console:
    def __init__(self, session):
        import omni.ui as ui
        from omni.kit.viewport.utility import get_active_viewport
        from scene.cell import CAMERAS

        self.session = session
        self.pending = self.launch = None
        self.cameras, self.cases = {}, {}
        self.viewport = get_active_viewport()
        if self.viewport is None:
            raise RuntimeError("The Kit operator console needs an active viewport.")
        self.camera("Overview")
        self.window = ui.Window("A2M  |  Die cooling", width=480, height=320)
        with self.window.frame:
            with ui.VStack(spacing=7):
                ui.Label("Cooling circuit C02   /   Maintenance restart review")
                with ui.HStack(spacing=3):
                    for camera in CAMERAS:
                        self.cameras[camera] = ui.Button(camera, clicked_fn=lambda c=camera: self.camera(c))
                ui.Label("Acquire a simulated circulation test")
                with ui.HStack(spacing=3):
                    for case in SCENARIOS:
                        self.cases[case] = ui.Button(case.replace("_", " "), clicked_fn=lambda c=case: self.select(c))
                self.status = ui.Label(session.status, word_wrap=True)
                self.details = ui.Label("", word_wrap=True)
                self.confirm_button = ui.Button("Operator confirmation: start the physical casting simulation",
                                                clicked_fn=self.confirm)

    def camera(self, name):
        self.viewport.camera_path = "/World/Cameras/" + name

    def select(self, case):
        if self.session.proc is not None or self.launch is not None:
            return
        # Clear the previous permission in the button callback, before the next Kit tick.
        self.session.result = None
        self.pending = case
        self.session.status = f"{case}: acquisition queued."

    def confirm(self):
        session = self.session
        if self.pending or session.proc or not session.result or session.result["decision"]["action"] != RESTART:
            session.status = "Casting cycle inhibited. Complete a supported acquisition and MCP review."
            return
        self.launch = session.case

    def update(self):
        if self.pending:
            case, self.pending = self.pending, None
            try:
                self.session.start(case)
            except (OSError, ValueError, RuntimeError) as exc:
                self.session.status = str(exc)
        self.session.poll()
        self.status.text = self.session.status
        self.details.text = ("Evidence: " + ", ".join(self.session.result["decision"]["evidence_ids"])
                             if self.session.result else "")


def exercise_buttons(app, console):
    """Drive native omni.ui buttons, including attempts before, during and after review."""
    from process.cycle import authorize
    from control.review import EXPECTED
    from isaacsim.core.version import get_version

    session = console.session
    report = {"driver": "omni.ui.Button.call_clicked_fn", "isaac_version": list(get_version()),
              "camera_buttons": [], "interlocks": [], "reviews": []}
    cmd, env = reviewer_command(session.out / "normal")
    probe = "import sys,json,importlib.util as u;print(json.dumps({'executable':sys.executable,'prefix':sys.prefix,'ignores_python_env':sys.flags.ignore_environment,'fastmcp':u.find_spec('fastmcp').origin}))"
    info = subprocess.run([*cmd[:2], "-c", probe], env=env, cwd=BASE, text=True, capture_output=True,
                          check=True, timeout=30)
    report["reviewer"] = json.loads(info.stdout)
    if not report["reviewer"]["ignores_python_env"] or Path(report["reviewer"]["executable"]).resolve() != Path(cmd[0]):
        raise RuntimeError("Unexpected reviewer interpreter")
    if "--upstream" not in cmd:
        raise RuntimeError("The console integration exercise requires the upstream A2M checkout.")

    def press_inhibited(context):
        console.confirm_button.call_clicked_fn()
        if console.launch is not None or "inhibited" not in session.status:
            raise RuntimeError(f"The cycle confirmation should be inhibited: {context}")
        report["interlocks"].append(context)

    for name, button in console.cameras.items():
        button.call_clicked_fn()
        if str(console.viewport.camera_path) != "/World/Cameras/" + name:
            raise RuntimeError(f"Camera callback failed for {name}")
        report["camera_buttons"].append(name)
    press_inhibited("no acquisition")
    for case in ("normal", "missing", "stale", "partial_blockage", "normal"):
        had_review = session.result is not None
        console.cases[case].call_clicked_fn()
        if console.pending != case or session.result is not None:
            raise RuntimeError(f"Selection callback failed to invalidate previous evidence: {case}")
        press_inhibited(f"{case} queued" + (" after previous review" if had_review else ""))
        console.update()
        if session.proc is None:
            raise RuntimeError(f"{case} acquisition or reviewer startup failed: {session.status}")
        press_inhibited(f"{case} in progress")
        deadline = time.monotonic() + 120
        while app.is_running() and session.proc and time.monotonic() < deadline:
            app.update()
            console.update()
        if not session.result:
            raise RuntimeError(f"{case} review incomplete: {session.status}")
        result, decision = session.result, session.result["decision"]
        action = decision["action"]
        if action != EXPECTED[case] or decision["production_command_sent"]:
            raise RuntimeError(f"Unexpected recommendation: {decision}")
        if (result["a2m_client"] != "upstream A2M wrappers + FastMCP" or result["transport"] != "MCP stdio"
                or result["evidence_source"] != "Isaac Sim USD sensor readback / reduced-order cooling model"):
            raise RuntimeError("The live sensor or A2M review path changed.")
        if action not in console.status.text or any(k not in console.details.text for k in decision["evidence_ids"]):
            raise RuntimeError("The operator labels do not display the completed review.")
        if authorize(session.out / case, False) is not None:
            raise RuntimeError("Simulator authorization was granted without confirmation.")
        tools = [call["tool"] for call in result["trace"]]
        if tools != ["check_available_processes", "get_submodels", "get_maintenance", "get_circuit_observations"]:
            raise RuntimeError(f"Unexpected A2M tool sequence: {tools}")
        report["reviews"].append({"case": case, "action": action, "reason": decision["reason"],
                                  "evidence_ids": decision["evidence_ids"], "capture_id": result["capture_id"],
                                  "client": result["a2m_client"], "tools": tools, "status_label": console.status.text,
                                  "evidence_label": console.details.text, "production_command_sent": False})
        if action != RESTART:
            press_inhibited(f"completed {case}")
            if authorize(session.out / case, True) is not None:
                raise RuntimeError(f"The process gate accepted {case}.")
    console.confirm_button.call_clicked_fn()
    if console.launch != "normal":
        raise RuntimeError("The completed normal review could not be confirmed.")
    if report["reviews"][0]["capture_id"] != report["reviews"][-1]["capture_id"]:
        raise RuntimeError("Repeated acquisition produced a different normal evidence snapshot.")
    return report


def interactive(app, stage, world, out, acquire, exercise=False):
    session = OperatorSession(stage, world, out / "live", acquire)
    console = Console(session)
    report = None
    try:
        if exercise:
            report = exercise_buttons(app, console)
        else:
            while app.is_running() and console.window.visible and not console.launch:
                console.update()
                app.update()
        return console.launch, report
    finally:
        console.window.visible = False
        session.close()
