"""Запуск браузера, ожидание элементов, работа с cookie."""

from __future__ import annotations

import json
import os
import random
import re
import socket
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import unquote

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from .proxy_pool import Proxy

EXTENSION_MANIFEST = """
{
  "name": "Proxy auth",
  "version": "1.0",
  "manifest_version": 3,
  "permissions": ["webRequest", "webRequestAuthProvider"],
  "host_permissions": ["<all_urls>"],
  "background": {"service_worker": "background.js"}
}
"""

STEALTH_JS = """
(() => {
  try {
    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en', 'ru-RU', 'ru']});
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8});
    Object.defineProperty(navigator, 'deviceMemory', {get: () => 8});
  } catch (e) {}
  try {
    const makePlugin = (name, filename, desc) => {
      const plugin = Object.create(Plugin.prototype);
      plugin.name = name; plugin.filename = filename; plugin.description = desc;
      plugin.length = 0;
      return plugin;
    };
    const plugins = [
      makePlugin('PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('Chrome PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
      makePlugin('Chromium PDF Viewer', 'internal-pdf-viewer', 'Portable Document Format'),
    ];
    Object.defineProperty(navigator, 'plugins', {get: () => plugins});
  } catch (e) {}
  if (!window.chrome) window.chrome = {};
  if (!window.chrome.runtime) window.chrome.runtime = {};
  try {
    const original = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (param) {
      if (param === 37445) return 'Google Inc. (Intel)';
      if (param === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 630, OpenGL 4.5)';
      return original.call(this, param);
    };
    if (window.WebGL2RenderingContext) {
      const original2 = WebGL2RenderingContext.prototype.getParameter;
      WebGL2RenderingContext.prototype.getParameter = function (param) {
        if (param === 37445) return 'Google Inc. (Intel)';
        if (param === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 630, OpenGL 4.5)';
        return original2.call(this, param);
      };
    }
  } catch (e) {}
  try {
    const query = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = (params) =>
      params.name === 'notifications'
        ? Promise.resolve({state: Notification.permission})
        : query(params);
  } catch (e) {}
  try {
    Object.defineProperty(navigator, 'connection', {
      get: () => ({effectiveType: '4g', downlink: 10, rtt: 50, saveData: false}),
    });
  } catch (e) {}
})();
"""

TURNSTILE_HOOK = """
(() => {
  if (window.__cfHookInstalled) return;
  window.__cfHookInstalled = true;
  const timer = setInterval(() => {
    if (!window.turnstile) return;
    clearInterval(timer);
    const original = window.turnstile.render;
    window.turnstile.render = (target, params) => {
      window.__cfParams = {
        sitekey: params.sitekey,
        data: params.cData,
        pagedata: params.chlPageData,
        action: params.action,
        pageurl: location.href,
        userAgent: navigator.userAgent,
      };
      window.__cfCallback = params.callback;
      return original ? original.call(window.turnstile, target, params) : undefined;
    };
  }, 25);

  const hcTimer = setInterval(() => {
    if (!window.hcaptcha || !window.hcaptcha.render) return;
    clearInterval(hcTimer);
    const original = window.hcaptcha.render;
    window.hcaptcha.render = (target, params) => {
      window.__hcParams = {
        sitekey: params.sitekey,
        pageurl: location.href,
        userAgent: navigator.userAgent,
        invisible: !!params.invisible,
      };
      if (params.callback) window.__hcCallback = params.callback;
      return original ? original.call(window.hcaptcha, target, params) : undefined;
    };
  }, 25);
  setTimeout(() => { clearInterval(timer); clearInterval(hcTimer); }, 60000);
})();
"""

EXTENSION_SCRIPT = """
const USER = %s;
const PASS = %s;
chrome.webRequest.onAuthRequired.addListener(
  (details, callback) => callback({authCredentials: {username: USER, password: PASS}}),
  {urls: ["<all_urls>"]},
  ["asyncBlocking"]
);
"""


class BrowserError(RuntimeError):
    pass


def _build_auth_extension(proxy: Proxy) -> str:
    directory = Path(tempfile.mkdtemp(prefix="proxy-auth-"))
    (directory / "manifest.json").write_text(EXTENSION_MANIFEST, encoding="utf-8")
    (directory / "background.js").write_text(
        EXTENSION_SCRIPT % (json.dumps(proxy.username), json.dumps(proxy.password)),
        encoding="utf-8",
    )
    return str(directory)


def _chrome_binary() -> str | None:
    candidates = [
        os.environ.get("CHROME_PATH"),
        os.environ.get("LOCALAPPDATA", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES", "") + r"\Google\Chrome\Application\chrome.exe",
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Google\Chrome\Application\chrome.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _edge_binary() -> str | None:
    candidates = [
        os.environ.get("EDGE_PATH"),
        os.environ.get("PROGRAMFILES(X86)", "") + r"\Microsoft\Edge\Application\msedge.exe",
        os.environ.get("PROGRAMFILES", "") + r"\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/microsoft-edge",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _create_drission(
    args: list[str],
    *,
    proxy: Proxy | None,
    headless: bool,
    extension_dir: str | None,
    user_data_dir: str | None,
):
    """Запускает Chrome через DrissionPage и отдаёт Selenium-подобную обёртку."""
    from DrissionPage import ChromiumOptions, ChromiumPage

    from .drission_driver import DPDriver

    port = _free_port()
    options = ChromiumOptions()
    options.set_local_port(port)
    for arg in args:
        if arg.startswith("--proxy-server") or arg.startswith("--headless"):
            continue
        options.set_argument(arg)
    if headless:
        options.headless(True)
    if proxy:
        options.set_proxy(proxy.chrome_url)
    if extension_dir:
        options.add_extension(extension_dir)
    if user_data_dir:
        options.set_user_data_dir(user_data_dir)

    page = ChromiumPage(options)
    time.sleep(0.8)
    return DPDriver(page)


def _create_edge(args: list[str], edge: str):
    from selenium import webdriver
    from selenium.webdriver.edge.options import Options
    from selenium.webdriver.edge.service import Service

    options = Options()
    options.binary_location = edge
    for arg in args:
        options.add_argument(arg)
    return webdriver.Edge(options=options, service=Service())


def create_driver(
    *,
    proxy: Proxy | None = None,
    headless: bool = False,
    window_x: int = 40,
    window_y: int = 40,
    block_assets: bool = True,
    page_load_timeout: int = 60,
    channel: str = "auto",
    engine: str = "auto",
    intercept_turnstile: bool = False,
    stealth: bool = True,
    user_data_dir: str | None = None,
):
    """Создаёт браузер: Chrome (stealth) или Edge, если Chrome не найден."""
    binary = _chrome_binary()
    edge = _edge_binary()
    extension_dir = None

    common_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,900",
        f"--window-position={int(window_x)},{int(window_y)}",
        "--lang=en-US",
        "--force-device-scale-factor=1",
    ]
    if headless:
        common_args.append("--headless=new")
    if user_data_dir:
        os.makedirs(user_data_dir, exist_ok=True)
        common_args.append(f"--user-data-dir={user_data_dir}")

    if proxy:
        common_args.append(f"--proxy-server={proxy.chrome_url}")
        if proxy.has_auth:
            extension_dir = _build_auth_extension(proxy)
            common_args.append(f"--load-extension={extension_dir}")
            common_args.append(f"--disable-extensions-except={extension_dir}")

    driver = None
    errors: list[str] = []
    use_edge = channel == "edge" or (channel == "auto" and not binary and bool(edge))
    prefer_drission = engine in ("auto", "drission") and binary is not None

    if prefer_drission:
        try:
            driver = _create_drission(
                common_args,
                proxy=proxy,
                headless=headless,
                extension_dir=extension_dir,
                user_data_dir=user_data_dir,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"DrissionPage: {exc}")

    if driver is None and use_edge:
        if not edge:
            raise BrowserError("Edge не найден, а Chrome не установлен")
        try:
            driver = _create_edge(common_args, edge)
        except Exception as exc:  # noqa: BLE001
            raise BrowserError(f"Не удалось запустить Edge: {exc}") from exc
    elif driver is None:
        try:
            import undetected_chromedriver as uc

            options = uc.ChromeOptions()
            for arg in common_args:
                options.add_argument(arg)
            kwargs = {"options": options, "use_subprocess": True}
            if binary:
                kwargs["browser_executable_path"] = binary
            driver = uc.Chrome(**kwargs)
        except Exception as exc:  # noqa: BLE001 - нужен откат на любой сбой
            errors.append(f"undetected-chromedriver: {exc}")
            try:
                if edge:
                    driver = _create_edge(common_args, edge)
                else:
                    from selenium import webdriver
                    from selenium.webdriver.chrome.options import Options
                    from selenium.webdriver.chrome.service import Service

                    options = Options()
                    for arg in common_args:
                        options.add_argument(arg)
                    driver = webdriver.Chrome(options=options, service=Service())
            except Exception as exc2:  # noqa: BLE001
                errors.append(f"selenium: {exc2}")
                raise BrowserError(
                    "Не удалось запустить браузер. Установите Chrome. " + " | ".join(errors)
                ) from exc2

    driver._proxy_extension_dir = extension_dir  # type: ignore[attr-defined]
    driver.set_page_load_timeout(page_load_timeout)

    if stealth:
        _apply_stealth(driver)
    if intercept_turnstile:
        try:
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument", {"source": TURNSTILE_HOOK}
            )
        except WebDriverException:
            pass
    if block_assets:
        try:
            driver.execute_cdp_cmd(
                "Network.setBlockedURLs",
                {"urls": ["*.css", "*.woff", "*.woff2", "*.ttf", "*.otf"]},
            )
            driver.execute_cdp_cmd("Network.enable", {})
        except WebDriverException:
            pass
    return driver


def cdp_click(driver, x: float, y: float) -> None:
    for event in ("mouseMoved", "mousePressed", "mouseReleased"):
        driver.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": event,
                "x": x,
                "y": y,
                "button": "left",
                "clickCount": 1,
            },
        )
        time.sleep(0.05)


def click_cloudflare_checkbox(driver, use_actions: bool = False) -> bool:
    """Кликает по чекбоксу Turnstile: виджет в закрытом shadow DOM."""
    rect = None
    for _ in range(10):
        try:
            rect = driver.execute_script(
                """
                const input = document.querySelector('input[name="cf-turnstile-response"]');
                if (!input) return null;
                let node = input;
                for (let i = 0; i < 3 && node.parentElement; i++) node = node.parentElement;
                const box = node.getBoundingClientRect();
                return box.width > 200 ? box.toJSON() : null;
                """
            )
        except WebDriverException:
            rect = None
        if rect:
            break
        time.sleep(0.5)
    if not rect:
        return False

    x = rect["x"] + 32
    y = rect["y"] + rect["height"] / 2
    try:
        if use_actions:
            from selenium.webdriver.common.action_chains import ActionChains

            ActionChains(driver).move_by_offset(int(x), int(y)).click().perform()
            return True
        driver.execute_cdp_cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        time.sleep(0.45)
        driver.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
        time.sleep(0.12)
        driver.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1},
        )
    except WebDriverException:
        return False
    return True


def turnstile_params(driver) -> dict | None:
    try:
        params = driver.execute_script("return window.__cfParams || null")
    except WebDriverException:
        return None
    if not isinstance(params, dict) or not params.get("sitekey"):
        return None
    params.setdefault("data", None)
    params.setdefault("pagedata", None)
    params.setdefault("action", None)
    return params


def apply_turnstile_token(driver, token: str) -> bool:
    try:
        applied = driver.execute_script(
            """
            if (typeof window.__cfCallback === 'function') {
              window.__cfCallback(arguments[0]);
              return 'callback';
            }
            const input = document.querySelector('[name="cf-turnstile-response"]');
            if (input) {
              input.value = arguments[0];
              input.dispatchEvent(new Event('input', {bubbles: true}));
              input.dispatchEvent(new Event('change', {bubbles: true}));
              return 'input';
            }
            return false;
            """,
            token,
        )
        return bool(applied)
    except WebDriverException:
        return False


def hcaptcha_frame(driver):
    try:
        frames = driver.find_elements(
            By.XPATH, "//iframe[contains(@src, 'hcaptcha.com') and contains(@src, 'frame=challenge')]"
        )
    except WebDriverException:
        return None
    return frames[0] if frames else None


def hcaptcha_sitekey(driver, frame) -> str | None:
    try:
        src = frame.get_attribute("src") or ""
    except WebDriverException:
        return None
    match = re.search(r"[?&]sitekey=([^&]+)", src)
    return unquote(match.group(1)) if match else None


def hcaptcha_params(driver) -> dict | None:
    try:
        params = driver.execute_script("return window.__hcParams || null")
    except WebDriverException:
        return None
    if isinstance(params, dict) and params.get("sitekey"):
        return params
    return None


def apply_hcaptcha_token(driver, token: str) -> bool:
    try:
        return bool(
            driver.execute_script(
                """
                if (typeof window.__hcCallback === 'function') {
                  window.__hcCallback(arguments[0]);
                }
                const set = (el) => {
                  if (!el) return false;
                  el.value = arguments[0];
                  el.dispatchEvent(new Event('input', {bubbles: true}));
                  el.dispatchEvent(new Event('change', {bubbles: true}));
                  return true;
                };
                let ok = false;
                for (const sel of ['[name="h-captcha-response"]', '[name="g-recaptcha-response"]']) {
                  for (const el of document.querySelectorAll(sel)) ok = set(el) || ok;
                }
                return ok;
                """,
                token,
            )
        )
    except WebDriverException:
        return False


def _apply_stealth(driver) -> None:
    """Патчит отпечаток браузера перед первой навигацией."""
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument", {"source": STEALTH_JS}
        )
    except WebDriverException:
        pass
    try:
        driver.execute_script(STEALTH_JS)
    except WebDriverException:
        pass
    try:
        user_agent = driver.execute_script("return navigator.userAgent")
        user_agent = user_agent.replace("HeadlessChrome", "Chrome")
        driver.execute_cdp_cmd(
            "Network.setUserAgentOverride",
            {
                "userAgent": user_agent,
                "acceptLanguage": "en-US,en,ru-RU,ru",
                "platform": "Win32",
            },
        )
        driver.execute_cdp_cmd("Emulation.setLocaleOverride", {"locale": "en-US"})
        driver.execute_cdp_cmd(
            "Emulation.setTimezoneOverride", {"timezoneId": "Europe/Moscow"}
        )
    except WebDriverException:
        pass


def human_pause(driver) -> None:
    """Небольшое движение мышью и прокрутка, чтобы оживить страницу."""
    try:
        driver.execute_script("window.scrollBy(0, arguments[0]);", random.randint(30, 120))
        driver.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": random.randint(200, 900),
                "y": random.randint(180, 600),
            },
        )
    except WebDriverException:
        pass


def wait_present(driver, xpath: str, timeout: float = 15):
    try:
        return WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.XPATH, xpath))
        )
    except TimeoutException:
        return None


def wait_first(driver, xpaths: Iterable[str], timeout: float = 20):
    """Возвращает первый найденный элемент по списку XPath."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for xpath in xpaths:
            try:
                elements = driver.find_elements(By.XPATH, xpath)
            except WebDriverException:
                continue
            for element in elements:
                try:
                    if element.is_displayed() and element.is_enabled():
                        return element
                except WebDriverException:
                    continue
        time.sleep(0.35)
    return None


def click(driver, element) -> None:
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center', behavior:'instant'});",
            element,
        )
    except WebDriverException:
        pass
    try:
        element.click()
    except WebDriverException:
        driver.execute_script("arguments[0].click();", element)


def human_type(driver, element, text: str) -> None:
    try:
        try:
            element.click()
        except WebDriverException:
            driver.execute_script("arguments[0].click();", element)
        element.clear()
        for char in text:
            element.send_keys(char)
            time.sleep(random.uniform(0.02, 0.07))
    except WebDriverException:
        driver.execute_script(
            """
            const el = arguments[0];
            el.focus();
            const setter = Object.getOwnPropertyDescriptor(
              HTMLInputElement.prototype, 'value').set;
            setter.call(el, arguments[1]);
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
            """,
            element,
            text,
        )


def page_text(driver) -> str:
    try:
        return driver.find_element(By.TAG_NAME, "body").text or ""
    except WebDriverException:
        return ""


def get_cookies(driver) -> list[dict]:
    try:
        return driver.execute_cdp_cmd("Network.getAllCookies", {}).get("cookies", [])
    except WebDriverException:
        return []


def session_key(cookies: Iterable[dict]) -> str | None:
    for cookie in cookies:
        if cookie.get("name") == "sessionKey" and cookie.get("value"):
            return cookie["value"]
    return None


def save_screenshot(driver, directory: Path, name: str) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.png"
    try:
        driver.save_screenshot(str(path))
        return str(path)
    except WebDriverException:
        return ""


def quit_driver(driver) -> None:
    if not driver:
        return
    try:
        driver.quit()
    except Exception:  # noqa: BLE001 - uc иногда падает при закрытии
        pass
    try:
        driver.quit = lambda: None  # __del__ uc повторно дергает quit
    except Exception:  # noqa: BLE001
        pass

    cleanup_extensions(getattr(driver, "_proxy_extension_dir", None))


def cleanup_extensions(driver_options_ext: str | None) -> None:
    if driver_options_ext and os.path.isdir(driver_options_ext):
        shutil.rmtree(driver_options_ext, ignore_errors=True)
