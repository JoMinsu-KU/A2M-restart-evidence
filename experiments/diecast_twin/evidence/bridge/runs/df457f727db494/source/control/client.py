"""A2M discovery/submodel tool conventions and two interchangeable MCP clients.

The optional upstream adapter invokes the original AI_Agent/Tool/mcp_client.py
functions of the upstream A2M project. Only get_client is rebound for this isolated
process, so no original AFPM PLC or registry address is ever contacted.
"""
import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[1]


class StdioClient:
    def __init__(self, model):
        self.model = Path(model).resolve()
        self.sequence = 0

    async def __aenter__(self):
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "control.server", "--aas", str(self.model), cwd=str(PROJECT),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024)
        try:
            self.hello = await self.request("initialize", {"protocolVersion": "2025-03-26",
                "clientInfo": {"name": "a2m-diecast-review", "version": "1.0"}, "capabilities": {}})
            await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.catalog = (await self.request("tools/list", {}))["tools"]
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *args):
        self.process.stdin.close()
        try:
            await asyncio.wait_for(self.process.wait(), 5)
        except asyncio.TimeoutError:
            self.process.kill()
            await self.process.wait()

    async def _send(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        await self.process.stdin.drain()

    async def request(self, method, params):
        self.sequence += 1
        await self._send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})
        wire = await asyncio.wait_for(self.process.stdout.readline(), 20)
        if not wire:
            raise RuntimeError(f"MCP server closed before replying to {method}")
        data = json.loads(wire)
        if data.get("id") != self.sequence or "error" in data:
            raise RuntimeError(f"MCP request failed: {data}")
        return data["result"]

    async def call(self, name, args):
        result = await self.request("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            raise ValueError(result["content"][0]["text"])
        return json.loads(result["content"][0]["text"])


class BlockingStdioClient:
    """MCP over anonymous OS pipes, also usable with Windows loopback disabled."""
    def __init__(self, model, *, server_module="control.server", server_options=()):
        self.model = Path(model).resolve()
        self.sequence = 0
        self.server_module = server_module
        self.server_options = list(server_options)

    def __enter__(self):
        self.process = subprocess.Popen([sys.executable, "-m", self.server_module, "--aas", str(self.model), *self.server_options],
            cwd=PROJECT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            self.request("initialize", {"protocolVersion": "2025-03-26",
                "clientInfo": {"name": "a2m-diecast-review", "version": "1.0"}, "capabilities": {}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.catalog = self.request("tools/list", {})["tools"]
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()

    def send(self, message):
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.sequence += 1
        self.send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"MCP server closed before replying to {method}")
        data = json.loads(line)
        if data.get("id") != self.sequence or "error" in data:
            raise RuntimeError(f"MCP request failed: {data}")
        return data["result"]

    def call(self, name, args):
        result = self.request("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            raise ValueError(result["content"][0]["text"])
        return json.loads(result["content"][0]["text"])


@asynccontextmanager
async def upstream_client(model, checkout, *, server_module="control.server", server_options=()):
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    path = Path(checkout) / "AI_Agent" / "Tool" / "mcp_client.py"
    if not path.is_file():
        raise FileNotFoundError(f"Missing upstream A2M client: {path}")
    spec = importlib.util.spec_from_file_location("a2m_checkout_mcp_client", path)
    original = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(original)
    transport = StdioTransport(command=sys.executable, args=["-m", server_module, "--aas", str(Path(model).resolve()), *server_options], cwd=str(PROJECT))
    async with Client(transport) as sdk:
        @asynccontextmanager
        async def connected():
            yield sdk

        original.get_client = connected

        class UpstreamClient:
            async def call(self, name, args):
                if name == "check_available_processes":
                    return json.loads(await original.check_available_processes())
                if name == "get_submodels":
                    return json.loads(await original.get_submodels(args["process_name"]))
                result = await sdk.call_tool(name, args)
                blocks = getattr(result, "content", result)
                return json.loads(blocks[0].text)

        wrapper = UpstreamClient()
        wrapper.catalog = [{"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
                           for t in await sdk.list_tools()]
        yield wrapper


async def with_inspection_client(snapshot, checkout, execute, *, server_module, server_options=()):
    """Run the same synchronous inspection policy over either supported MCP transport."""
    opts = {"server_module": server_module, "server_options": server_options}
    if checkout is None:
        def portable():
            with BlockingStdioClient(snapshot, **opts) as client:
                return execute(client.call, client.catalog)
        return await asyncio.to_thread(portable)
    loop = asyncio.get_running_loop()
    async with upstream_client(snapshot, checkout, **opts) as client:
        def send(name, arguments):
            task = asyncio.run_coroutine_threadsafe(client.call(name, arguments), loop)
            try:
                return task.result(timeout=30)
            except TimeoutError:
                task.cancel()
                raise RuntimeError("Timed out waiting for the local A2M tool") from None
        return await asyncio.to_thread(execute, send, client.catalog)
