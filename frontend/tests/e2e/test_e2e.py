"""End-to-end: real backend + built frontend + real browser.

    cd frontend && npm run build        # once
    pytest frontend/tests/e2e -q         # starts both servers on free ports

Set TDB_E2E_SHOTS=/some/dir to save screenshots of each step.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from evaluation.sample_data import build_sample  # noqa: E402

SHOTS = os.environ.get("TDB_E2E_SHOTS")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url: str, timeout: float = 30) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"{url} did not come up")


@pytest.fixture(scope="module")
def app_url():
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        msg = "frontend/dist is missing: run `npm run build` in frontend/ first"
        (pytest.fail if os.environ.get("CI") else pytest.skip)(msg)  # a skipped e2e must never look green in CI
    api_port, web_port = free_port(), free_port()
    data = tempfile.mkdtemp(prefix="tdb-e2e-")
    env = {**os.environ, "TDB_DATA_DIR": data, "TDB_SECRET_KEY": "e2e-secret-e2e-secret-e2e-secret-1234",
           "TDB_ENV": "test", "TDB_LOG_LEVEL": "WARNING", "TDB_API_URL": f"http://127.0.0.1:{api_port}",
           "TDB_CORS_ORIGINS": f"http://127.0.0.1:{web_port}"}
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app_factory", "--factory", "--port", str(api_port)],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    web = subprocess.Popen(["npx", "vite", "preview", "--port", str(web_port), "--strictPort", "--host", "127.0.0.1"],
                           cwd=ROOT / "frontend", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(f"http://127.0.0.1:{api_port}/api/health")
        wait_for(f"http://127.0.0.1:{web_port}/")
        yield f"http://127.0.0.1:{web_port}"
    finally:
        for p in (web, api):
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


@pytest.fixture(scope="module")
def sample_csv(tmp_path_factory) -> Path:
    messy, _, _ = build_sample(300, seed=5)
    p = tmp_path_factory.mktemp("e2e") / "sales_messy.csv"
    messy.to_csv(p, index=False)
    return p


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=True)


def test_full_journey(app_url, sample_csv):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        page.set_default_timeout(15000)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        # --- sign up
        page.goto(app_url)
        shot(page, "01-auth")
        page.get_by_role("button", name="Need an account? Create one").click()
        page.get_by_label("Email").fill("e2e@example.com")
        page.get_by_label("Password").fill("correct-horse-battery")
        page.get_by_role("button", name="Create account").click()
        expect(page.get_by_text("Start with a messy file")).to_be_visible()

        # --- upload and see the quality report
        page.set_input_files("#file", str(sample_csv))
        expect(page.get_by_role("heading", name="What we found in sales_messy.csv")).to_be_visible()
        expect(page.get_by_text("duplicate records detected")).to_be_visible()
        # the injected quantity outliers are not just flagged: the table's own Revenue = Unit Price x Quantity pins them down
        expect(page.get_by_text("recomputed from the table's own arithmetic")).to_be_visible()
        expect(page.get_by_label("Your datasets")).to_contain_text("rows")  # the sidebar must not stay on "Processing..."
        expect(page.get_by_label("Your datasets")).not_to_contain_text("Processing")
        shot(page, "02-overview")

        # --- cleaning: accept a kind, then undo one decision
        page.get_by_role("tab", name="Cleaning").click()
        ledger = page.get_by_test_id("ledger")
        expect(ledger.get_by_text("to review")).to_be_visible()
        page.get_by_role("button", name="Duplicate records").click()
        page.get_by_role("button", name="Accept all to review").click()
        expect(page.get_by_text("Nothing left to review here.")).to_be_visible()
        page.get_by_label("Show").select_option("accepted")
        expect(page.get_by_test_id("changes").get_by_role("row").nth(1)).to_contain_text("applied")
        shot(page, "03-cleaning-accepted")
        first_undo = page.get_by_role("button", name="Undo decision on change").first
        first_undo.click()
        page.get_by_label("Show").select_option("pending")
        expect(page.get_by_test_id("changes").get_by_role("row").nth(1)).to_contain_text("Duplicate")  # back in the queue
        page.get_by_label("Inspect row", exact=False).first.click()
        expect(page.get_by_text("Decision history")).to_be_visible()
        shot(page, "04-row-inspector")
        page.get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Accept all to review").first.click()

        # --- analyst: answer, clarification, refusal
        page.get_by_role("tab", name="Analyst").click()
        page.get_by_label("Your question").fill("total revenue by region")
        page.get_by_role("button", name="Ask").click()
        expect(page.get_by_test_id("headline")).to_contain_text("Total revenue by region")
        expect(page.get_by_test_id("chart").locator(".main-svg").first).to_be_visible()
        shot(page, "05-answer")

        page.get_by_label("Your question").fill("total revenue in 2024")
        page.get_by_role("button", name="Ask").click()
        expect(page.get_by_test_id("clarify")).to_contain_text("Which date column")
        page.get_by_role("button", name="Order Date").click()
        expect(page.get_by_test_id("headline")).to_contain_text("The total revenue is")
        shot(page, "06-clarified")

        page.get_by_label("Your question").fill("predict next year's revenue")
        page.get_by_role("button", name="Ask").click()
        expect(page.get_by_test_id("refused")).to_contain_text("not predict the future")

        # --- save a report and find it again
        page.get_by_label("Your question").fill("average unit price by product")
        page.get_by_role("button", name="Ask").click()
        expect(page.get_by_test_id("headline")).to_be_visible()
        page.get_by_role("button", name="Save report").click()
        expect(page.get_by_text("Saved to Reports")).to_be_visible()
        page.get_by_role("tab", name="Reports").click()
        expect(page.get_by_role("button", name="Average unit price by product")).to_be_visible()
        page.get_by_role("button", name="Average unit price by product").click()
        expect(page.get_by_test_id("headline")).to_be_visible()
        shot(page, "07-reports")

        assert not [e for e in errors if "favicon" not in e], errors
        page.get_by_role("button", name="Sign out").click()
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        browser.close()
