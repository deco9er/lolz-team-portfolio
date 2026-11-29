"""Сценарий регистрации одного аккаунта."""

from __future__ import annotations

import random
import re
import threading
import time
from pathlib import Path
from typing import Callable

from selenium.webdriver.common.by import By

from . import browser, selectors
from . import settings as app_settings
from .captcha import CaptchaError, TurnstileSolver
from .crowmail import CrowMailClient, CrowMailError, Mailbox
from .proxy_pool import Proxy

LOGIN_URL = "https://claude.ai/login"

Level = str
Emit = Callable[[str, str], None]


class FlowError(RuntimeError):
    pass


class RegistrationFlow:
    def __init__(
        self,
        *,
        client: CrowMailClient,
        mailbox: Mailbox,
        proxy: Proxy | None,
        settings: dict,
        emit: Emit,
        is_cancelled: Callable[[], bool],
        screenshot_dir: Path,
        on_captcha: Callable[[str, str], None] | None = None,
        manual_done: threading.Event | None = None,
        on_driver: Callable[[object], None] | None = None,
    ) -> None:
        self.client = client
        self.mailbox = mailbox
        self.proxy = proxy
        self.settings = settings
        self.emit = emit
        self.is_cancelled = is_cancelled
        self.screenshot_dir = screenshot_dir
        self.on_captcha = on_captcha
        self.manual_done = manual_done or threading.Event()
        self.on_driver = on_driver
        self.driver = None
        self.phone_mode = False

    def _check_cancel(self) -> None:
        if self.is_cancelled():
            raise FlowError("Остановлено пользователем")

    def _shot(self, name: str) -> str:
        if not self.driver:
            return ""
        path = browser.save_screenshot(self.driver, self.screenshot_dir, name)
        if path:
            self.emit("debug", f"Скриншот: {path}")
        return path

    def _dump(self, name: str) -> None:
        try:
            html = self.driver.page_source
        except Exception:  # noqa: BLE001
            return
        target = self.screenshot_dir / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.html"
        try:
            target.write_text(html, encoding="utf-8")
            self.emit("debug", f"HTML сохранён: {target}")
        except OSError:
            pass

    def run(self) -> dict:
        cfg_browser = self.settings["browser"]
        try:
            self.emit("info", "Запуск браузера")
            self.driver = browser.create_driver(
                proxy=self.proxy,
                headless=bool(cfg_browser.get("headless")),
                window_x=int(cfg_browser.get("window_x", 40)),
                window_y=int(cfg_browser.get("window_y", 40)),
                block_assets=bool(cfg_browser.get("block_assets", True)),
                channel=str(cfg_browser.get("channel", "auto")),
                engine=str(cfg_browser.get("engine", "auto")),
                intercept_turnstile=True,
                stealth=bool(cfg_browser.get("stealth", True)),
                user_data_dir=(
                    str(app_settings.DATA_DIR / "profile")
                    if cfg_browser.get("persistent_profile", True)
                    else None
                ),
            )
        except browser.BrowserError as exc:
            raise FlowError(str(exc)) from exc
        if self.on_driver:
            self.on_driver(self.driver)

        try:
            self._check_cancel()
            self.emit("info", f"Открываю {LOGIN_URL}")
            try:
                self.driver.get(LOGIN_URL)
            except Exception:  # noqa: BLE001 - таймаут загрузки не критичен
                pass

            browser.human_pause(self.driver)
            self._wait_challenge()
            self._accept_cookies()
            self._enter_email()
            self._check_cancel()
            link = self._wait_for_link()
            self._check_cancel()
            self._open_link(link)
            cookies = self._finish_login(link)
            return {
                "cookies": cookies,
                "session_key": browser.session_key(cookies) or "",
                "phone": self.phone_mode,
            }
        except FlowError:
            self._shot("error")
            self._dump("error")
            raise
        except Exception as exc:  # noqa: BLE001
            self._shot("error")
            self._dump("error")
            raise FlowError(f"Сбой сценария: {exc}") from exc
        finally:
            if self.driver:
                browser.quit_driver(self.driver)

    # --- шаги -----------------------------------------------------------
    def _accept_cookies(self) -> None:
        button = browser.wait_first(self.driver, selectors.COOKIE_ACCEPT, timeout=4)
        if button:
            browser.click(self.driver, button)
            self.emit("debug", "Баннер cookie закрыт")

    def _click_turnstile(self, use_actions: bool = False) -> None:
        if browser.click_cloudflare_checkbox(self.driver, use_actions=use_actions):
            self.emit("debug", "Клик по проверке Cloudflare")
            return
        iframe = browser.wait_first(self.driver, selectors.TURNSTILE_IFRAMES, timeout=1)
        if not iframe:
            return
        try:
            self.driver.switch_to.frame(iframe)
            box = browser.wait_first(
                self.driver,
                ["//input[@type='checkbox']", "//label[contains(@class,'cb')]", "//body"],
                timeout=2,
            )
            if box:
                browser.click(self.driver, box)
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                self.driver.switch_to.default_content()
            except Exception:  # noqa: BLE001
                pass

    def _challenge_shown(self) -> bool:
        try:
            if self.driver.find_elements(By.CSS_SELECTOR, 'input[name="cf-turnstile-response"]'):
                return True
            title = (self.driver.title or "").lower()
        except Exception:  # noqa: BLE001
            return False
        if any(
            marker in title
            for marker in (
                "just a moment",
                "checking your browser",
                "attention required",
                "один момент",
                "проверка браузера",
                "verify you are human",
            )
        ):
            return True
        text = browser.page_text(self.driver).lower()[:500]
        return any(
            marker in text
            for marker in (
                "checking your browser",
                "проверка браузера",
                "performing security verification",
                "verify you are human",
                "подтвердите, что вы человек",
            )
        )

    def _solve_captcha(self) -> bool:
        cfg_captcha = self.settings.get("captcha", {})
        api_key = (cfg_captcha.get("api_key") or "").strip()
        if not api_key:
            return False

        params = None
        for _ in range(20):
            self._check_cancel()
            params = browser.turnstile_params(self.driver)
            if params:
                break
            time.sleep(0.5)
        if not params:
            self.emit("warning", "Параметры капчи не перехвачены, кликаю вручную")
            return False

        self.emit("info", "Решаю капчу через RuCaptcha")
        solver = TurnstileSolver(
            api_key,
            base_url=str(cfg_captcha.get("base_url") or "https://api.rucaptcha.com"),
            timeout=float(cfg_captcha.get("timeout", 150)),
        )
        try:
            token = solver.solve(
                params, on_status=lambda status: self.emit("debug", f"Капча: {status}")
            )
        except CaptchaError as exc:
            self.emit("warning", f"Капча не решена: {exc}. Пробую кликнуть вручную")
            return False

        if not browser.apply_turnstile_token(self.driver, token):
            self.emit("warning", "Не удалось применить токен капчи")
            return False
        self.emit("success", "Токен капчи применён")
        time.sleep(8)
        return True

    def _manual_mode(self) -> bool:
        return str(self.settings.get("captcha", {}).get("mode", "auto")) == "manual"

    def _await_manual(self, kind: str) -> None:
        """Пауза: капчу проходит человек в открытом браузере."""
        shot = self._shot(f"captcha-{kind}")
        label = "Cloudflare" if kind == "cloudflare" else "hCaptcha"
        self.emit("warning", f"Нужна ручная проверка ({label}). Пройдите её в браузере")
        if self.on_captcha:
            self.on_captcha(kind, shot)

        timeout = float(self.settings.get("captcha", {}).get("manual_timeout", 300))
        self.manual_done.clear()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_cancel()
            if self.manual_done.is_set():
                self.emit("info", "Ручная проверка отмечена как пройденная")
                return
            if kind == "cloudflare":
                if not self._challenge_shown():
                    return
            elif not browser.hcaptcha_frame(self.driver):
                return
            time.sleep(1)
        self.emit("warning", f"Ручная проверка не отмечена за {int(timeout)} с, продолжаю")

    def _wait_challenge(self) -> None:
        """Ждёт прохождения проверки Cloudflare и появления формы."""
        announced = False
        attempt = 0
        captcha_tried = False
        manual_used = False
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            self._check_cancel()
            if browser.wait_first(
                self.driver, selectors.EMAIL_INPUT + selectors.EMAIL_ENTRY, timeout=1
            ):
                return
            if self._challenge_shown():
                if not announced:
                    self.emit("info", "Проверка Cloudflare, пробую пройти")
                    announced = True
                if self._manual_mode() and not manual_used:
                    manual_used = True
                    self._await_manual("cloudflare")
                    continue
                if not captcha_tried and self.settings.get("captcha", {}).get("api_key"):
                    captcha_tried = True
                    self._solve_captcha()
                    continue
                self._click_turnstile(use_actions=attempt % 2 == 1)
                attempt += 1
                time.sleep(6)
            else:
                time.sleep(1.5)
        self.emit("warning", "Проверка Cloudflare не завершилась, пробую продолжить")

    def _email_form_open(self) -> bool:
        return browser.wait_first(self.driver, selectors.EMAIL_INPUT, timeout=0.4) is not None

    def _email_accepted(self) -> bool:
        if not self._email_form_open():
            return True
        button = browser.wait_first(self.driver, selectors.SUBMIT, timeout=0.3)
        if button is not None:
            try:
                if not button.is_enabled():
                    return True
            except Exception:  # noqa: BLE001
                return True
        text = browser.page_text(self.driver).lower()
        return any(
            marker in text
            for marker in (
                "check your inbox",
                "check your email",
                "we sent",
                "sent you",
                "magic link",
                "проверьте почту",
            )
        )

    def _submit(self) -> bool:
        button = browser.wait_first(self.driver, selectors.SUBMIT, timeout=6)
        if not button:
            return False
        browser.click(self.driver, button)
        return True

    def _enter_email(self) -> None:
        self.emit("info", "Ищу поле ввода почты")
        field = browser.wait_first(self.driver, selectors.EMAIL_INPUT, timeout=6)
        if not field:
            entry = browser.wait_first(self.driver, selectors.EMAIL_ENTRY, timeout=8)
            if entry:
                browser.click(self.driver, entry)
                self.emit("debug", "Нажата кнопка входа по почте")
                field = browser.wait_first(self.driver, selectors.EMAIL_INPUT, timeout=15)
        if not field:
            self._shot("no-email-field")
            raise FlowError("Поле ввода почты не найдено")

        for attempt in range(1, 4):
            self._check_cancel()
            field = browser.wait_first(self.driver, selectors.EMAIL_INPUT, timeout=3)
            if field:
                browser.human_type(self.driver, field, self.mailbox.address)
                self.emit("info", f"Введён адрес {self.mailbox.address} (попытка {attempt})")
            time.sleep(2.5)
            self._skip_hcaptcha()
            if not self._submit():
                raise FlowError("Кнопка продолжения не найдена")

            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                self._check_cancel()
                if self._email_accepted():
                    self.emit("info", "Форма принята, жду письмо")
                    return
                if self._skip_hcaptcha():
                    time.sleep(1)
                    self._submit()
                time.sleep(0.7)

            text = browser.page_text(self.driver).lower()
            self.emit("warning", f"Форма не принята, повторяю ({attempt}/3)")
            for marker, message in (
                ("already", "Похоже, адрес уже зарегистрирован"),
                ("invalid", "Claude считает адрес некорректным"),
                ("too many", "Слишком много попыток, нужен другой прокси"),
            ):
                if marker in text:
                    self.emit("warning", message)
            if attempt < 3 and self.settings.get("captcha", {}).get("api_key"):
                self._solve_hcaptcha()

        self._shot("email-form-rejected")
        raise FlowError("Claude не принял форму с почтой после трёх попыток")

    def _wait_for_link(self) -> str:
        token = ""
        for attempt in range(6):
            try:
                token = self.client.get_token(self.mailbox.address, self.mailbox.password)
                break
            except CrowMailError as exc:
                self.emit("warning", f"Токен ящика не получен: {exc}")
                time.sleep(3 + attempt * 2)
        if not token:
            raise FlowError("Не удалось авторизоваться в почтовом ящике")
        self.emit("debug", "Токен ящика получен")

        def on_poll(attempt: int, remaining: int) -> None:
            self.emit("debug", f"Проверка ящика #{attempt}, осталось {remaining} с")

        def on_resend() -> None:
            button = browser.wait_first(
                self.driver,
                [
                    "//*[contains(text(), 'Try sending again')]",
                    "//*[contains(text(), 'Resend email')]",
                    "//a[contains(., 'Resend email')]",
                    "//button[contains(., 'Resend')]",
                ],
                timeout=2,
            )
            if button:
                browser.click(self.driver, button)
                self.emit("info", "Письмо запрошено повторно")

        try:
            link, message = self.client.wait_for_link(
                token,
                timeout=float(self.settings["crowmail"].get("poll_timeout", 180)),
                interval=float(self.settings["crowmail"].get("poll_interval", 4)),
                cancel=self.is_cancelled,
                on_poll=on_poll,
                on_resend=on_resend,
            )
        except CrowMailError as exc:
            raise FlowError(str(exc)) from exc
        self.emit(
            "info",
            f"Письмо «{message.get('subject', 'без темы')}» получено, ссылка извлечена",
        )
        return link

    def _open_link(self, link: str) -> None:
        self.emit("info", "Открываю ссылку входа в новой вкладке")
        self.login_window = self.driver.current_window_handle
        try:
            self.driver.switch_to.new_window("tab")
            self.driver.get(link)
            time.sleep(random.uniform(1.5, 3))
            browser.human_pause(self.driver)
        except Exception:  # noqa: BLE001
            self.login_window = self.driver.current_window_handle

    def _skip_hcaptcha(self) -> bool:
        """Пробует пропустить hCaptcha кнопкой Skip (бесплатный путь)."""
        try:
            frames = self.driver.find_elements(
                By.XPATH,
                "//iframe[contains(@src, 'hcaptcha.com') and contains(@src, 'frame=challenge')]",
            )
        except Exception:  # noqa: BLE001
            return False
        for frame in frames:
            try:
                self.driver.switch_to.frame(frame)
                if not getattr(self, "_hcaptcha_dumped", False):
                    self._hcaptcha_dumped = True
                    try:
                        buttons = [
                            (b.text or b.get_attribute("class") or "?")
                            for b in self.driver.find_elements(By.TAG_NAME, "button")
                        ]
                        self.emit("debug", f"hCaptcha кнопки: {buttons}")
                    except Exception:  # noqa: BLE001
                        pass
                button = browser.wait_first(
                    self.driver,
                    [
                        "//button[contains(., 'Skip')]",
                        "//button[contains(., 'Пропустить')]",
                        "//button[contains(@class,'skip')]",
                        "//div[contains(@class,'skip')]",
                    ],
                    timeout=1,
                )
                if not button:
                    buttons = self.driver.find_elements(By.TAG_NAME, "button")
                    if len(buttons) == 1:
                        button = buttons[0]
                if button:
                    browser.click(self.driver, button)
                    self.emit("debug", "hCaptcha пропущена кнопкой Skip")
                    return True
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    self.driver.switch_to.default_content()
                except Exception:  # noqa: BLE001
                    pass
        return False

    def _solve_hcaptcha(self) -> bool:
        cfg_captcha = self.settings.get("captcha", {})
        api_key = (cfg_captcha.get("api_key") or "").strip()
        if not api_key:
            return False
        params = browser.hcaptcha_params(self.driver)
        sitekey = params.get("sitekey") if params else None
        page_url = params.get("pageurl") if params else None
        if not sitekey:
            frame = browser.hcaptcha_frame(self.driver)
            if frame:
                sitekey = browser.hcaptcha_sitekey(self.driver, frame)
        if not sitekey:
            return False

        self.emit("info", "Решаю hCaptcha через RuCaptcha")
        solver = TurnstileSolver(
            api_key,
            base_url=str(cfg_captcha.get("base_url") or "https://api.rucaptcha.com"),
            timeout=float(cfg_captcha.get("timeout", 150)),
        )
        try:
            token = solver.solve_hcaptcha(
                page_url or self.driver.current_url,
                sitekey,
                on_status=lambda status: self.emit("debug", f"hCaptcha: {status}"),
            )
        except CaptchaError as exc:
            self.emit("warning", f"hCaptcha не решена: {exc}")
            return False

        browser.apply_hcaptcha_token(self.driver, token)
        frame = browser.hcaptcha_frame(self.driver)
        if frame:
            try:
                self.driver.switch_to.frame(frame)
                browser.apply_hcaptcha_token(self.driver, token)
                submit = browser.wait_first(
                    self.driver,
                    ["//button[contains(., 'Verify')]", "//button[contains(., 'Submit')]"],
                    timeout=2,
                )
                if submit:
                    browser.click(self.driver, submit)
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    self.driver.switch_to.default_content()
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(4)
        return True

    def _read_code_from_link_tab(self, link: str) -> str:
        """Повторно открывает ссылку: израсходованная ссылка показывает код."""
        for _ in range(3):
            self._check_cancel()
            try:
                self.driver.get(link)
            except Exception:  # noqa: BLE001
                pass
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                self._check_cancel()
                self._skip_hcaptcha()
                match = re.search(r"\b(\d{6})\b", browser.page_text(self.driver))
                if match:
                    return match.group(1)
                time.sleep(1)
        return ""

    def _code_fallback(self, link: str) -> list[dict] | None:
        self.emit("warning", "Пробую войти по коду из письма")
        code = self._read_code_from_link_tab(link)
        if not code:
            self.emit("warning", "Код в письме не найден")
            return None

        try:
            self.driver.switch_to.window(self.login_window)
        except Exception:  # noqa: BLE001
            return None

        trigger = browser.wait_first(
            self.driver,
            [
                "//*[contains(text(), 'Enter verification code')]",
                "//*[contains(text(), 'Use verification code')]",
                "//*[contains(text(), 'Введите код')]",
                "//button[contains(., 'code')]",
            ],
            timeout=5,
        )
        if trigger:
            browser.click(self.driver, trigger)
            time.sleep(1)

        field = browser.wait_first(
            self.driver,
            [
                "//input[@autocomplete='one-time-code']",
                "//input[@inputmode='numeric']",
                "//input[@type='text' and not(@type='email')]",
                "//form//input",
            ],
            timeout=8,
        )
        if not field:
            return None
        browser.human_type(self.driver, field, code)
        self._submit()
        self.emit("info", f"Код {code} отправлен")

        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            self._check_cancel()
            cookies = browser.get_cookies(self.driver)
            if browser.session_key(cookies):
                return cookies
            time.sleep(1)
        return None

    def _finish_login(self, link: str) -> list[dict]:
        deadline = time.monotonic() + 90
        marker_seen = False
        clicked = False
        skipped = 0
        solved = False
        retries = 0
        manual_used = False

        while time.monotonic() < deadline:
            self._check_cancel()
            cookies = browser.get_cookies(self.driver)
            if browser.session_key(cookies):
                self.emit("success", "sessionKey получен")
                return cookies

            if retries < 3 and "couldn't verify your browser" in browser.page_text(self.driver).lower():
                retries += 1
                button = browser.wait_first(
                    self.driver,
                    [
                        "//button[contains(., 'Try again')]",
                        "//a[contains(., 'Try again')]",
                        "//button[contains(., 'Попробовать снова')]",
                    ],
                    timeout=2,
                )
                if button:
                    browser.click(self.driver, button)
                    self.emit("warning", "Браузер не подтверждён, нажимаю «Try again»")
                    time.sleep(4)
                    continue

            if self._manual_mode() and not manual_used and browser.hcaptcha_frame(self.driver):
                manual_used = True
                self._await_manual("hcaptcha")
                continue
            if skipped < 2 and self._skip_hcaptcha():
                skipped += 1
                time.sleep(3)
                continue
            if not solved and self.settings.get("captcha", {}).get("api_key"):
                solved = True
                if self._solve_hcaptcha():
                    continue

            if not marker_seen:
                marker = browser.wait_first(
                    self.driver, selectors.VERIFICATION_MARKERS, timeout=1
                )
                if marker:
                    marker_seen = True
                    self.emit("debug", "Страница подтверждения загружена")
                    continue

            if marker_seen and not clicked:
                checkbox = browser.wait_first(
                    self.driver, selectors.PHONE_CHECKBOX, timeout=2
                )
                if checkbox:
                    try:
                        if not checkbox.is_selected():
                            browser.click(self.driver, checkbox)
                        self.phone_mode = True
                        self.emit("info", "Отмечен вариант с телефоном")
                    except Exception:  # noqa: BLE001
                        self.emit("debug", "Не удалось отметить чекбокс")
                clicked = True
                time.sleep(1)
                button = browser.wait_first(
                    self.driver, selectors.VERIFICATION_CONTINUE, timeout=3
                )
                if button:
                    try:
                        browser.click(self.driver, button)
                        self.emit("debug", "Нажата кнопка продолжения")
                    except Exception:  # noqa: BLE001
                        pass
            time.sleep(1)

        cookies = self._code_fallback(link)
        if cookies:
            self.emit("success", "sessionKey получен по коду")
            return cookies

        self._shot("no-session-key")
        raise FlowError("sessionKey не появился за отведённое время")
