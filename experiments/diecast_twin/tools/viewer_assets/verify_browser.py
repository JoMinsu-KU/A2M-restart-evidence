"""Verify that the generated single-file viewer works offline in a real browser."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("viewer", type=Path)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    evidence_dir = args.viewer.resolve().parent
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True, timeout=15000)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, offline=True)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(args.viewer.resolve().as_uri(), timeout=15000)
        if (evidence_dir / "production" / "physics-check.json").exists():
            page.locator("#production-tab").click()
            assert page.locator("#process-chart path").count() == 1
            page.locator("#metric").select_option("7")
            page.locator("#process-frame").focus()
            page.keyboard.press("End")
            assert page.locator("#cycle-phase").inner_text() == "사이클 완료"
            if (evidence_dir / "production/cavity-flow.npz").is_file():
                import numpy as np

                with np.load(evidence_dir / "production/cavity-flow.npz") as field:
                    last_volumes = field["branch_volume_m3"][-1] * 1e6
                assert page.locator("#fast-chart path").count() == 2
                page.locator("#fast-frame").focus()
                page.keyboard.press("End")
                displayed = page.locator("#fast-value").inner_text()
                assert all(f"{v:.2f} cm³" in displayed for v in last_volumes)
            if (evidence_dir / "production/film-frames.json").is_file():
                page.wait_for_function(
                    'document.querySelector("#cycle-film").duration > 0', timeout=10000
                )
                assert page.locator("#cycle-film").evaluate("v=>v.videoWidth") > 0
                page.locator("#cycle-film").evaluate("v=>{v.currentTime=3.0;}")
                page.wait_for_function(
                    'document.querySelector("#cycle-film").currentTime >= 2.9'
                )
                page.locator("#cycle-film").evaluate("async v=>{v.muted=true;await v.play()}")
                page.wait_for_function(
                    'document.querySelector("#cycle-film").currentTime >= 3.5', timeout=6000
                )
                page.locator("#cycle-film").evaluate("v=>v.pause()")
        page.locator("#review-tab").click()
        for case in ["normal", "missing", "stale", "partial_blockage"]:
            page.locator("#case").select_option(case)
            result = json.loads(
                (evidence_dir / case / "review.json").read_text(encoding="utf-8")
            )
            expected = {
                "RECOMMEND_RESTART": "재개 권고",
                "REQUEST_CHECK": "재확인 요청",
                "HOLD": "재개 보류",
            }
            assert (
                page.locator("#action").inner_text() == expected[result["decision"]["action"]]
            )
            assert page.locator("#trace details").count() == len(result["trace"])
            assert page.locator("#chart path").count() == 2
        for button in page.locator("#cameras button").all():
            button.click()
            page.wait_for_function(
                'document.querySelector("#camera-image").complete && document.querySelector("#camera-image").naturalWidth > 0',
                timeout=5000,
            )
        page.locator("#frame").focus()
        page.keyboard.press("Home")
        assert float(page.locator("#frame-time").inner_text().split()[0]) < 1.1
        page.keyboard.press("End")
        assert float(page.locator("#frame-time").inner_text().split()[0]) > 1.1
        page.locator("#case").select_option("normal")
        page.locator("#cameras button").first.click()
        if args.screenshot:
            if page.locator("#production-tab").is_visible():
                page.locator("#production-tab").click()
            page.evaluate("window.scrollTo(0,0)")
            page.screenshot(path=str(args.screenshot))
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(120)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print(
        "Offline browser check passed: physics timeline, embedded film playback when present, four actual decisions, camera assets, keyboard timeline, mobile layout."
    )


if __name__ == "__main__":
    main()
