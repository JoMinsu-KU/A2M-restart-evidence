"""Run the industrial A2M tool workflow over MCP, or review an Isaac evidence file."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from . import aas
from .client import BlockingStdioClient, upstream_client
from .cooling import CoolingRun, DEFAULT_DURATION, SCENARIOS
from .review import EXPECTED, RESTART, review, review_blocking


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == data:
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # Dropbox/Windows search may briefly hold a new artifact open.
        for attempt in range(7):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == 6:
                    raise
                time.sleep(0.04 * 2 ** attempt)
    finally:
        temp.unlink(missing_ok=True)


def record_capture(out, files):
    """Bind a particular input and complete trace, independently of later runs."""
    canonical = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    immutable = Path(out) / "captures" / digest
    for name, document in files.items():
        target = immutable / name
        if not target.exists():
            write_json(target, document)
    return digest


async def _using_checkout(model, upstream):
    async with upstream_client(model, upstream) as client:
        result = await review(client)
        result["tool_catalog"] = client.catalog
        return result


def run_evidence(evidence, out, upstream=None):
    out = Path(out)
    env = aas.build(evidence)
    # Each reader receives its own immutable snapshot even if output paths
    # are reused by another run while its server is starting.
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=out, suffix=".aas.json", delete=False) as f:
        model = Path(f.name)
        json.dump(env, f, ensure_ascii=False, allow_nan=False)
    try:
        if upstream:
            result = asyncio.run(_using_checkout(model, upstream))
        else:
            with BlockingStdioClient(model) as client:
                result = review_blocking(client)
                result["tool_catalog"] = client.catalog
    finally:
        model.unlink(missing_ok=True)
    result.update({"scenario": evidence.get("scenario"), "evaluated_at": evidence["evaluated_at"],
                   "evidence_source": evidence["source"], "transport": "MCP stdio",
                   "a2m_client": "upstream A2M wrappers + FastMCP" if upstream else "portable A2M process tool adapter"})
    result["capture_id"] = record_capture(out, {"evidence.json": evidence, "aas.json": env, "review.json": result})
    write_json(out / "evidence.json", evidence)
    write_json(out / "aas.json", env)
    write_json(out / "review.json", result)
    write_json(out / "latest.json", {"capture_id": result["capture_id"], "path": "captures/" + result["capture_id"]})
    return result


def summarize(results):
    output = {}
    for method in ("baseline", "decision"):
        unsafe = unnecessary = exact = 0
        for r in results:
            expected = EXPECTED[r["scenario"]]
            chosen = r[method]["action"]
            unsafe += chosen == RESTART and expected != RESTART
            unnecessary += chosen != RESTART and expected == RESTART
            exact += chosen == expected
        output[method] = {"runs": len(results), "expected_action_matches": exact,
                          "unsupported_restart_recommendations": unsafe,
                          "unnecessary_referrals_or_holds": unnecessary}
    return output


def evaluate(args):
    if args.run:
        evidence = json.loads(args.run.read_text(encoding="utf-8-sig"))
        result = run_evidence(evidence, args.out, args.upstream)
        print(json.dumps(result["decision"], ensure_ascii=True))
        return
    results = []
    for case in SCENARIOS if args.all else (args.case,):
        sim = CoolingRun(case)
        sim.advance(args.duration)
        result = run_evidence(sim.evidence(), args.out / case if args.all else args.out, args.upstream)
        print(f"{case:18} {result['decision']['action']:20} {result['decision']['reason']}")
        results.append(result)
    if args.all:
        write_json(args.out / "summary.json", {"scope": "scripted synthetic cases; no operator-time or field-safety estimates",
                   "duration_s": args.duration, "reference": EXPECTED, "methods": summarize(results)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", type=Path, help="Review externally captured CoolingRun.evidence() JSON")
    mode.add_argument("--case", choices=SCENARIOS, default="normal")
    mode.add_argument("--all", action="store_true", help="Run all four reference cases")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION)
    parser.add_argument("--upstream", type=Path, help="Invoke original A2M client wrappers from this checkout; requires FastMCP 2.2")
    args = parser.parse_args()
    evaluate(args)


if __name__ == "__main__":
    main()
