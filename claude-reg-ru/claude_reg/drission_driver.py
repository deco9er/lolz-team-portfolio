"""Мост между Selenium-подобным API и DrissionPage.

DrissionPage запускает Chrome с хорошим антидетектом, а сценарию нужен
привычный интерфейс: get/find_elements/execute_script/switch_to.
"""

from __future__ import annotations

from typing import Any

from selenium.webdriver.common.by import By


class DPElement:
    def __init__(self, element):
        self.ele = element

    @property
    def text(self) -> str:
        try:
            return self.ele.text or ""
        except Exception:  # noqa: BLE001
            return ""

    @property
    def tag_name(self) -> str:
        return self.ele.tag

    def is_displayed(self) -> bool:
        try:
            return bool(self.ele.states.is_displayed)
        except Exception:  # noqa: BLE001
            return False

    def is_enabled(self) -> bool:
        try:
            return bool(self.ele.states.is_enabled)
        except Exception:  # noqa: BLE001
            return False

    def is_selected(self) -> bool:
        try:
            return bool(self.ele.states.is_selected)
        except Exception:  # noqa: BLE001
            return False

    def get_attribute(self, name: str) -> str | None:
        try:
            return self.ele.attr(name)
        except Exception:  # noqa: BLE001
            return None

    def click(self) -> None:
        try:
            self.ele.click()
        except Exception:  # noqa: BLE001
            self.ele.click(by_js=True)

    def clear(self) -> None:
        self.ele.clear()

    def send_keys(self, text: str) -> None:
        self.ele.input(text, clear=False)


class SwitchTo:
    def __init__(self, driver: "DPDriver"):
        self.driver = driver

    def frame(self, element) -> None:
        index = self.driver.execute_script(
            "return Array.from(document.querySelectorAll('iframe,frame')).indexOf(arguments[0])",
            element,
        )
        self.driver.ctx = self.driver.ctx.get_frame(int(index))

    def default_content(self) -> None:
        self.driver.ctx = self.driver.page

    def window(self, handle: str) -> None:
        self.driver._activate(handle)

    def new_window(self, kind: str = "tab") -> str:
        tab = self.driver.page.new_tab()
        self.driver._tabs.append(tab)
        self.driver.page = tab
        self.driver.ctx = tab
        return tab.tab_id


class DPDriver:
    """Selenium-подобная обёртка над ChromiumPage."""

    def __init__(self, page):
        self.page = page
        self.ctx = page
        self._tabs = [page]
        self.switch_to = SwitchTo(self)

    # --- страница -------------------------------------------------------
    def get(self, url: str) -> None:
        self.ctx.get(url)

    @property
    def title(self) -> str:
        try:
            return self.ctx.run_js("return document.title") or ""
        except Exception:  # noqa: BLE001
            return ""

    @property
    def current_url(self) -> str:
        return self.ctx.url

    def find_elements(self, by: str, value: str) -> list[DPElement]:
        locator = self._locator(by, value)
        try:
            return [DPElement(item) for item in self.ctx.eles(locator)]
        except Exception:  # noqa: BLE001
            return []

    def _locator(self, by: str, value: str) -> str:
        if by == By.CSS_SELECTOR:
            return f"css:{value}"
        if by == By.ID:
            return f"css:#{value}"
        if by == By.TAG_NAME:
            return f"tag:{value}"
        if by == By.CLASS_NAME:
            return f"css:.{value}"
        return f"xpath:{value}"

    def execute_script(self, script: str, *args: Any) -> Any:
        converted = [arg.ele if isinstance(arg, DPElement) else arg for arg in args]
        return self.ctx.run_js(script, *converted)

    def execute_cdp_cmd(self, command: str, params: dict | None = None) -> Any:
        return self.ctx.run_cdp(command, **(params or {}))

    @property
    def window_handles(self) -> list[str]:
        return [tab.tab_id for tab in self._tabs]

    @property
    def current_window_handle(self) -> str:
        return self.page.tab_id

    def _activate(self, handle: str) -> None:
        for tab in self._tabs:
            if tab.tab_id == handle:
                self.page = tab
                self.ctx = tab
                tab.set.activate()
                return

    def save_screenshot(self, path: str) -> bool:
        result = self.ctx.get_screenshot(path=path)
        return bool(result)

    def set_page_load_timeout(self, seconds: int) -> None:
        try:
            self.ctx.set.timeouts(base=seconds)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self) -> None:
        self.ctx.refresh()

    def quit(self) -> None:
        self.page.quit()
