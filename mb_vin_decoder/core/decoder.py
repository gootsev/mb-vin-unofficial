import asyncio
import re

import aiohttp
from bs4 import BeautifulSoup
from loguru import logger
from typing import Optional
from yarl import URL

from ..models.vehicle_data import VehicleData, VehicleImages
from ..models.exceptions import (
    MBVinDecoderError, CaptchaError, ParsingError,
    NetworkError, MaxRetriesExceededError
)
from ..utils.helpers import get_random_headers, extract_vin_hash_from_url
from .captcha_resolver import CaptchaResolver
from .parsers import MainPageParser, OptionsParser, ImagesParser
from config.config import (
    BASE_URL,
    MAX_RETRIES,
    REQUEST_TIMEOUT,
    RECAPTCHA_MIN_SCORE,
    MBVIN_USE_PLAYWRIGHT,
    MBVIN_PLAYWRIGHT_HEADFUL,
    PROXY_URL,
    PROXY_LOGIN,
    PROXY_PASSWORD,
)

class MBVinDecoder:
    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
        self.captcha_solver = CaptchaResolver()
        # Normalize to avoid accidental double slashes in URLs.
        self.base_url = BASE_URL.rstrip("/")
        self.home_url = f"{self.base_url}/"
        self.vin_hash: Optional[str] = None
        # Set to True when we observe mb.vin rate-limit/blocks (429 or /429/ redirect).
        # Used by the service layer to apply a shared cooldown and avoid request storms.
        self.saw_429: bool = False
        # Keep a consistent fingerprint (UA, Accept-Language) across requests.
        self.headers = get_random_headers()
        self.proxy_url: Optional[str] = PROXY_URL
        self.proxy_auth: Optional[aiohttp.BasicAuth] = (
            aiohttp.BasicAuth(PROXY_LOGIN, PROXY_PASSWORD)
            if (PROXY_LOGIN and PROXY_PASSWORD)
            else None
        )
        # Captcha params are detected from the main page because mb.vin changes
        # between reCAPTCHA widget versions (v2 vs Enterprise v3).
        self.recaptcha_action: Optional[str] = None
        self.recaptcha_field_name: str = "g-recaptcha-response"
        self.recaptcha_enterprise: bool = False

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()

    async def get_csrf_token(self) -> Optional[str]:
        """Get captcha site key from the main page.

        Legacy code expected a v2 widget: <div class="g-recaptcha" data-sitekey="...">.
        The current mb.vin page uses reCAPTCHA Enterprise (v3) and provides the key
        via `enterprise.js?render=<SITE_KEY>` and submits it as `recaptcha_token`.

        We keep the old method name to minimize surface changes, but it now detects
        v2/v3 Enterprise and stores the derived params on the instance.
        """
        try:
            async with self.session.get(
                self.home_url,
                headers=self.headers,
                proxy=self.proxy_url,
                proxy_auth=self.proxy_auth,
                ssl=False,
            ) as response:
                if response.status != 200:
                    logger.error(f"Failed to get main page: {response.status}")
                    return None

                html = await response.text()
                soup = BeautifulSoup(html, 'html.parser')

                # Default/reset each run.
                self.recaptcha_action = None
                self.recaptcha_field_name = "g-recaptcha-response"
                self.recaptcha_enterprise = False

                # Prefer Enterprise (v3): <script src=".../recaptcha/enterprise.js?render=SITE_KEY">
                enterprise_script = soup.find(
                    "script", src=re.compile(r"recaptcha/enterprise\.js\?render=", re.I)
                )
                if enterprise_script and enterprise_script.get("src"):
                    src = enterprise_script["src"]
                    m_key = re.search(r"render=([^&\"']+)", src)
                    if m_key:
                        site_key = m_key.group(1)
                        # mb.vin uses JS const ACTION = 'query';
                        # Important: avoid matching <form action="query.php"> in HTML.
                        m_action = re.search(
                            r"\bconst\s+ACTION\s*=\s*['\"]([^'\"]+)['\"]\s*;",
                            html,
                            re.I,
                        )
                        self.recaptcha_action = (
                            m_action.group(1) if m_action else "query"
                        )
                        self.recaptcha_field_name = "recaptcha_token"
                        self.recaptcha_enterprise = True
                        return site_key

                # Fallback: legacy v2 widget.
                captcha = soup.find("div", class_="g-recaptcha")
                if captcha:
                    site_key = captcha.get("data-sitekey")
                    if site_key:
                        self.recaptcha_action = None
                        self.recaptcha_field_name = "g-recaptcha-response"
                        self.recaptcha_enterprise = False
                        return site_key

                logger.error("Captcha not found on page")
                return None

        except Exception as e:
            logger.error(f"Error getting CSRF token: {e}")
            return None

    async def solve_captcha_and_submit(
        self, vin: str, site_key: str
    ) -> Optional[VehicleData]:
        """Решение капчи и отправка формы"""
        for retry_count in range(MAX_RETRIES):
            try:
                # If enabled, try the real browser flow first to avoid solver costs.
                if retry_count == 0 and self.recaptcha_enterprise and MBVIN_USE_PLAYWRIGHT:
                    try:
                        result_pw = await self._submit_with_playwright(
                            vin=vin,
                            site_key=site_key,
                        )
                        if result_pw:
                            return result_pw
                    except Exception as e:
                        logger.error(f"Playwright submit failed: {e}")

                # Решаем капчу
                captcha_response, solved_user_agent = await self.captcha_solver.resolve(
                    website_url=self.home_url,
                    website_key=site_key,
                    page_action=self.recaptcha_action,
                    minimum_score=RECAPTCHA_MIN_SCORE,
                    enterprise=self.recaptcha_enterprise,
                    proxy_url=self.proxy_url,
                    proxy_login=PROXY_LOGIN,
                    proxy_password=PROXY_PASSWORD,
                    user_agent=self.headers.get("User-Agent"),
                )
                if solved_user_agent:
                    # CapMonster Enterprise tasks can bind the token to UA.
                    self.headers["User-Agent"] = solved_user_agent

                async def _submit_form(captcha_token: str):
                    # Submission can be rate-limited (429). In that case, retry the
                    # POST with backoff using the same captcha token (to avoid extra
                    # CapMonster charges) before falling back to a fresh captcha.
                    form_data = {
                        "vin": vin,
                        self.recaptcha_field_name: captcha_token,
                    }

                    headers = dict(self.headers)
                    headers.update(
                        {
                            "Content-Type": "application/x-www-form-urlencoded",
                            "Origin": self.base_url,
                            "Referer": self.home_url,
                        }
                    )

                    request_url = f"{self.base_url}/query.php"
                    saw_429 = False
                    for submit_attempt in range(3):
                        async with self.session.post(
                            request_url,
                            data=form_data,
                            headers=headers,
                            allow_redirects=False,
                            proxy=self.proxy_url,
                            proxy_auth=self.proxy_auth,
                            ssl=False,
                        ) as response:
                            # mb.vin sometimes replies with a redirect to /429/
                            # instead of a direct 429 response. Do not follow it,
                            # otherwise we can hang waiting for the /429/ page.
                            if response.status in {301, 302, 303, 307, 308}:
                                location = response.headers.get("Location") or ""
                                final_url = (
                                    location
                                    if location.startswith("http")
                                    else f"{self.base_url}{location}"
                                )
                                if "/429/" in final_url:
                                    saw_429 = True
                                    self.saw_429 = True
                                    wait_s = min(15 * (2**submit_attempt), 120)
                                    logger.warning(
                                        f"Blocked (redirect to /429/); sleeping {wait_s}s and retrying... location={location!r}"
                                    )
                                    await asyncio.sleep(wait_s)
                                    continue

                                self.vin_hash = extract_vin_hash_from_url(final_url)
                                if self.vin_hash:
                                    return await self.parse_all_data(final_url), saw_429

                                logger.error(
                                    f"Unexpected redirect after submission: status={response.status} location={location!r}"
                                )
                                return None, saw_429

                            if response.status == 429:
                                saw_429 = True
                                self.saw_429 = True
                                # Often a WAF/rate limit. Log small preview for debugging.
                                try:
                                    body_preview = (await response.text())[:300].replace(
                                        "\n", " "
                                    )
                                except Exception:
                                    body_preview = "<unavailable>"
                                retry_after = response.headers.get("Retry-After")
                                base_wait = (
                                    int(retry_after)
                                    if (retry_after or "").isdigit()
                                    else 15
                                )
                                wait_s = min(base_wait * (2**submit_attempt), 120)
                                logger.warning(
                                    f"Rate limited (429) on submit; sleeping {wait_s}s and retrying... body~{body_preview!r}"
                                )
                                await asyncio.sleep(wait_s)
                                continue

                            if response.status != 200:
                                try:
                                    body_preview = (await response.text())[:300].replace(
                                        "\n", " "
                                    )
                                except Exception:
                                    body_preview = "<unavailable>"
                                logger.error(f"Submit failed: {response.status}")
                                logger.error(f"Body preview: {body_preview!r}")
                                return None, saw_429

                            result_html = await response.text()
                            final_url = str(response.url)

                            self.vin_hash = extract_vin_hash_from_url(final_url)

                            if "Something went wrong, please solve the captcha" in result_html:
                                logger.warning("Captcha rejected, retrying...")
                                await asyncio.sleep(2)
                                return None, saw_429

                            if "Please wait" in result_html or "redirect" in result_html.lower():
                                logger.info("Waiting for redirect timer...")
                                await asyncio.sleep(15)

                                if self.vin_hash:
                                    result_url = (
                                        f"{self.base_url}/vin/{self.vin_hash}/"
                                    )
                                    return await self.parse_all_data(result_url), saw_429

                            if self.vin_hash:
                                return await self.parse_all_data(final_url), saw_429

                            soup = BeautifulSoup(result_html, "html.parser")
                            error_msg = soup.find(
                                text=re.compile("Something went wrong", re.IGNORECASE)
                            )
                            if error_msg:
                                logger.warning("Captcha error detected, retrying...")
                                return None, saw_429

                            logger.error("Unexpected response after submission")
                            return None, saw_429

                    return None, saw_429

                result, saw_429 = await _submit_form(captcha_response)
                if result:
                    return result

                # If we keep hitting 429, try a real browser-based flow as a last
                # resort. This can produce a higher v3 score than solver-issued
                # tokens and keep a consistent fingerprint (proxy+UA+cookies).
                if saw_429 and self.recaptcha_enterprise and MBVIN_USE_PLAYWRIGHT:
                    logger.warning(
                        "Submit keeps returning 429; trying Playwright browser flow..."
                    )
                    try:
                        result_pw = await self._submit_with_playwright(
                            vin=vin,
                            site_key=site_key,
                        )
                        if result_pw:
                            return result_pw
                    except Exception as e:
                        logger.error(f"Playwright submit failed: {e}")

                # If we got here, submit never succeeded.
                # When we are rate-limited, do not burn more solver/browser attempts in
                # a tight loop; let the caller apply cooldown/backoff.
                if saw_429:
                    raise NetworkError("Blocked by mb.vin (429)")
                # Otherwise retry outer loop (new captcha).
                continue

            except NetworkError:
                raise
            except CaptchaError as e:
                logger.error(f"Captcha error: {e}")
                if retry_count == MAX_RETRIES - 1:
                    raise MaxRetriesExceededError("Max captcha retries exceeded")
                await asyncio.sleep(1)

            except Exception as e:
                logger.error(f"Error in submit process: {e}")
                if retry_count == MAX_RETRIES - 1:
                    raise NetworkError(f"Submit process failed: {e}")
                await asyncio.sleep(1)

        raise MaxRetriesExceededError("Max retries exceeded")

    async def _submit_with_playwright(self, *, vin: str, site_key: str) -> Optional[VehicleData]:
        """Submit VIN query using a real browser (Playwright).

        This is intentionally isolated and only used when enabled via
        `MBVIN_USE_PLAYWRIGHT=1` and we are blocked by /429/ on normal submit.
        """
        try:
            from playwright.async_api import async_playwright  # type: ignore
        except Exception as e:
            raise RuntimeError(f"Playwright is not available: {e}")

        if not self.session:
            raise RuntimeError("aiohttp session is not initialized")

        proxy_cfg = None
        if self.proxy_url:
            proxy_cfg = {"server": self.proxy_url}
            if PROXY_LOGIN and PROXY_PASSWORD:
                proxy_cfg.update({"username": PROXY_LOGIN, "password": PROXY_PASSWORD})

        # Headful Playwright (via Xvfb) tends to get a higher reCAPTCHA v3 score.
        # If enabled, the container MUST provide an X server (DISPLAY set).
        headless = not MBVIN_PLAYWRIGHT_HEADFUL

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=headless,
                proxy=proxy_cfg,
                args=["--no-sandbox"],
            )
            # Do NOT override User-Agent here. A mismatched UA (vs actual Chromium
            # build/platform) is enough to drop reCAPTCHA v3 score to a /429/ block.
            context = await browser.new_context(ignore_https_errors=True)
            page = await context.new_page()

            await page.goto(self.home_url, wait_until="domcontentloaded", timeout=60_000)

            # Align downstream aiohttp parsing requests with the real browser UA.
            try:
                real_ua = await page.evaluate("navigator.userAgent")
            except Exception:
                real_ua = None
            if real_ua:
                self.headers["User-Agent"] = str(real_ua)

            # Empirically, submitting too quickly after page load triggers an
            # immediate /429/ redirect even with a valid token. A short dwell
            # improves the Enterprise v3 score (closer to a real user session).
            await page.wait_for_timeout(2000)

            # Wait for enterprise reCAPTCHA to be ready.
            #
            # Important: do NOT touch `grecaptcha.enterprise.execute` in the wait predicate.
            # In headless automation it can throw `Invalid reCAPTCHA client id: null`
            # while the library is still initializing. Waiting for `.ready` is stable.
            await page.wait_for_function(
                "() => !!window.grecaptcha && !!window.grecaptcha.enterprise && !!window.grecaptcha.enterprise.ready",
                timeout=60_000,
            )

            action = self.recaptcha_action or "query"
            token = await page.evaluate(
                """async ({ siteKey, action }) => {
                    await new Promise((resolve) => window.grecaptcha.enterprise.ready(resolve));
                    return await window.grecaptcha.enterprise.execute(siteKey, { action });
                }""",
                {"siteKey": site_key, "action": action},
            )
            if not token:
                await browser.close()
                raise RuntimeError("Empty reCAPTCHA token from Playwright")

            # Fill VIN and token, then submit.
            await page.fill('input[name="vin"]', vin)
            await page.evaluate(
                """({ token }) => {
                    const el = document.querySelector('#recaptcha_token');
                    if (!el) throw new Error('recaptcha_token input not found');
                    el.value = token;
                }""",
                {"token": token},
            )

            await page.evaluate("document.querySelector('#vinQuery')?.submit()")

            # Wait until we either get redirected to a result page or blocked pages.
            await page.wait_for_url(
                re.compile(r".*/(vin/[a-f0-9]+/|429/|403/)$"),
                timeout=120_000,
            )
            final_url = page.url

            if "/429/" in final_url or "/403/" in final_url:
                await browser.close()
                logger.warning(f"Playwright flow blocked: {final_url}")
                return None

            self.vin_hash = extract_vin_hash_from_url(final_url)
            if not self.vin_hash:
                # Sometimes the URL may not include /vin/<hash>/ even though
                # the page content has it. Try one more extraction from content.
                html = await page.content()
                self.vin_hash = extract_vin_hash_from_url(html)

            # Sync cookies back into aiohttp so subsequent parsing requests can
            # reuse the same session context if needed.
            cookies = await context.cookies()
            for c in cookies:
                name = c.get("name")
                value = c.get("value")
                if name and value is not None:
                    self.session.cookie_jar.update_cookies({name: value}, URL(self.base_url))

            await browser.close()

        if not self.vin_hash:
            logger.error("Playwright submit succeeded but VIN hash not found")
            return None

        result_url = f"{self.base_url}/vin/{self.vin_hash}/"
        return await self.parse_all_data(result_url)

    async def parse_all_data(self, result_url: str) -> VehicleData:
        if not self.vin_hash:
            raise ParsingError("VIN hash not available")

        try:
            main_parser = MainPageParser(
                self.session,
                self.base_url,
                self.vin_hash,
                headers=self.headers,
                proxy_url=self.proxy_url,
                proxy_auth=self.proxy_auth,
            )
            main_data = await main_parser.parse(result_url)

            vin = main_data.get('vin', '') if isinstance(main_data, dict) else ''

            options_parser = OptionsParser(
                self.session,
                self.base_url,
                self.vin_hash,
                headers=self.headers,
                proxy_url=self.proxy_url,
                proxy_auth=self.proxy_auth,
            )
            images_parser = ImagesParser(
                self.session,
                self.base_url,
                self.vin_hash,
                vin=vin,
                headers=self.headers,
                proxy_url=self.proxy_url,
                proxy_auth=self.proxy_auth,
            )

            options_data, images_data = await asyncio.gather(
                options_parser.parse(),
                images_parser.parse(),
                return_exceptions=True
            )

            if isinstance(options_data, Exception):
                logger.warning(f"Options parsing failed: {options_data}")
                options_data = []
            if isinstance(images_data, Exception):
                logger.warning(f"Images parsing failed: {images_data}")
                images_data = VehicleImages()

            if not vin and not main_data and not options_data and not images_data.exterior and not images_data.interior:
                raise ParsingError("No vehicle data found for this VIN")

            return VehicleData(
                vin=vin,
                main_info=main_data if isinstance(main_data, dict) else {},
                options=options_data if isinstance(options_data, list) else [],
                images=images_data if isinstance(images_data, VehicleImages) else VehicleImages()
            )

        except Exception as e:
            raise ParsingError(f"Error parsing all data: {e}")

    async def decode_vin(self, vin: str) -> Optional[VehicleData]:
        """Основной метод для декодирования VIN"""
        try:
            site_key = await self.get_csrf_token()
            if not site_key:
                logger.error("Failed to get site key")
                return None

            logger.info(f"Got site key: {site_key}")

            result = await self.solve_captcha_and_submit(vin, site_key)
            return result

        except Exception as e:
            logger.error(f"Error in VIN decoding: {e}")
            return None
