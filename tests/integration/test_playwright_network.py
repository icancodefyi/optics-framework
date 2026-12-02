"""Network capture journeys: a page loads data from a local HTTP server and the suite asserts on the responses."""

import os

import pytest

pytest.importorskip("playwright.async_api")

from optics_framework.helper.execute import run_project  # noqa: E402
from tests.integration import network_site  # noqa: E402

pytestmark = pytest.mark.black_box

@pytest.fixture(scope="module")
def site_url():
    with network_site.serve() as url:
        yield url


@pytest.fixture(scope="module", autouse=True)
def _require_chromium():
    import asyncio
    from playwright.async_api import async_playwright

    async def launch():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            await browser.close()
    try:
        asyncio.run(launch())
    except Exception as e:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Chromium is not installed for Playwright: {e}")


CONFIG = """\
driver_sources:
  - playwright:
      enabled: true
      capabilities:
        headless: true
        element_timeout_ms: 3000
elements_sources:
  - playwright_find_element:
      enabled: true
  - playwright_page_source:
      enabled: true
"""

TEST_CASES = """\
test_case,test_step
Suite Setup,Open Site
Orders,Load Orders
Suite Teardown,Close Site
"""

ELEMENTS = network_site.elements_csv()


def _project(tmp_path, site_url, steps):
    modules = [
        "module_name,module_step,param_1",
        f"Open Site,Launch App,{site_url}",
        *(f"Load Orders,{step}" for step in steps),
        "Close Site,Close And Terminate App",
    ]
    files = {
        "config.yaml": CONFIG,
        "test_cases/test_cases.csv": TEST_CASES,
        "modules/modules.csv": "\n".join(modules) + "\n",
        "test_data/elements.csv": ELEMENTS,
    }
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return str(tmp_path)


# A redirect has no body, and only Playwright reports it as a response, so this journey is not in the shared table.
def test_an_assertion_keeps_waiting_when_the_latest_response_has_no_body_to_read(tmp_path, site_url):
    network_site.Handler.reset_flaky()
    steps = [
        "Capture Network Responses,/api/moved",
        "Press Element,${load_moved}",
        "Assert Network Response,/api/moved,302",
        "Press Element,${release_moved}",
        "Assert Network Response,/api/moved,200,Order #1042,10",
    ]
    assert run_project(_project(tmp_path, site_url, steps), use_printer=False) is True


@pytest.mark.parametrize(("steps", "passes"), network_site.JOURNEYS)
def test_a_suite_checks_the_responses_a_page_loads(tmp_path, site_url, steps, passes):
    network_site.Handler.reset_flaky()
    assert run_project(_project(tmp_path, site_url, steps), use_printer=False) is passes
