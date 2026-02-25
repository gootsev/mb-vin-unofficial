import asyncio
import time
from typing import Optional, Tuple
from urllib.parse import urlparse

import requests
from capmonster_python import RecaptchaV2Task
from loguru import logger

from ..models.exceptions import CaptchaError
from config.config import (
    CAPCHA_APIKEY,
    BASE_URL,
    SOLVECAPTCHA_API_KEY,
)


class CaptchaResolver:
    counter = 0
    capcha_lock = asyncio.Semaphore(10)

    async def resolve(
        self,
        website_url: str,
        website_key: str,
        *,
        page_action: Optional[str] = None,
        minimum_score: float = 0.7,
        enterprise: bool = False,
        force_enterprise: bool = False,
        proxy_url: Optional[str] = None,
        proxy_login: Optional[str] = None,
        proxy_password: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Tuple[str, Optional[str]]:
        """Resolve reCAPTCHA token via CapMonster Cloud.

        The mb.vin site migrated to reCAPTCHA Enterprise (v3) and now provides a
        `recaptcha_token` generated via `grecaptcha.enterprise.execute(...)`.

        We support:
        - reCAPTCHA v2 widget (legacy) via capmonster_python RecaptchaV2Task
        - reCAPTCHA v3 / Enterprise v3 via CapMonster Cloud API (createTask/getTaskResult)
        """
        async with self.capcha_lock:
            task = asyncio.to_thread(
                self._resolve_sync,
                website_url=website_url,
                website_key=website_key,
                page_action=page_action,
                minimum_score=minimum_score,
                enterprise=enterprise,
                force_enterprise=force_enterprise,
                proxy_url=proxy_url,
                proxy_login=proxy_login,
                proxy_password=proxy_password,
                user_agent=user_agent,
            )
            try:
                self.counter += 1
                logger.info(f"Attempting to solve captcha #{self.counter}")
                # Small jitter can help avoid hammering CapMonster in bursts.
                await asyncio.sleep(0.2)
                # _resolve_sync already has its own retry/timeout loop.
                # Using wait_for here would cancel the coroutine but NOT stop the
                # underlying thread, which can lead to leaked background work.
                result = await task
                logger.info(f"Captcha #{self.counter} solved successfully")
                return result
            except CaptchaError:
                raise
            except Exception as exc:
                raise CaptchaError(f"Captcha resolution failed: {exc}") from exc

    def _resolve_sync(
        self,
        website_url: str,
        website_key: str,
        page_action: Optional[str],
        minimum_score: float,
        enterprise: bool,
        force_enterprise: bool,
        proxy_url: Optional[str],
        proxy_login: Optional[str],
        proxy_password: Optional[str],
        user_agent: Optional[str],
    ) -> Tuple[str, Optional[str]]:
        try:
            # Legacy: reCAPTCHA v2 widget (no pageAction).
            if not enterprise and not page_action:
                capmonster = RecaptchaV2Task(CAPCHA_APIKEY)
                task_id = capmonster.create_task(website_url, website_key)
                result = capmonster.join_task_result(task_id)
                g_response = result.get("gRecaptchaResponse")
                if not g_response:
                    raise CaptchaError("Empty captcha response")
                return g_response, None

            # Prefer SolveCaptcha for reCAPTCHA v3 / Enterprise.
            # It supports passing the same proxy and User-Agent as the site request,
            # which can improve acceptance for v3 score-based checks.
            if SOLVECAPTCHA_API_KEY and page_action:
                try:
                    return self._solve_solvecaptcha_v3(
                        website_url=website_url,
                        website_key=website_key,
                        page_action=page_action,
                        minimum_score=minimum_score,
                        enterprise=enterprise or force_enterprise,
                        proxy_url=proxy_url,
                        proxy_login=proxy_login,
                        proxy_password=proxy_password,
                        user_agent=user_agent,
                    )
                except Exception as exc:
                    # Fall back to CapMonster if SolveCaptcha fails for any reason.
                    logger.warning(f"SolveCaptcha failed, falling back to CapMonster: {exc}")

            # Strategy (pragmatic):
            # - Proxyless v3 is fast and often works even when the site loads
            #   Enterprise JS.
            # - If the target rejects non-enterprise tokens (often via 429/403),
            #   we fall back to Enterprise task types.
            if not enterprise:
                task_types = ["RecaptchaV3TaskProxyless"] * 3
            else:
                if force_enterprise:
                    task_types = ["RecaptchaV3EnterpriseTask"] * 4 + [
                        "RecaptchaV3TaskProxyless"
                    ] * 2
                else:
                    task_types = ["RecaptchaV3TaskProxyless"] * 3 + [
                        "RecaptchaV3EnterpriseTask"
                    ] * 2

            last_error = None
            for task_type in task_types:
                payload = {
                    "clientKey": CAPCHA_APIKEY,
                    "task": {
                        "type": task_type,
                        "websiteURL": website_url,
                        "websiteKey": website_key,
                    },
                }
                if 0.1 <= float(minimum_score) <= 0.9:
                    payload["task"]["minScore"] = float(minimum_score)
                if page_action:
                    payload["task"]["pageAction"] = page_action
                # Only pass a UA for proxyless v3. For Enterprise tasks, CapMonster
                # executes via its own infrastructure; we instead rely on the UA
                # returned in `solution.userAgent` (if present).
                if user_agent and task_type != "RecaptchaV3EnterpriseTask":
                    payload["task"]["userAgent"] = user_agent
                # CapMonster Cloud does not accept "RecaptchaV3Task" (non-proxyless).
                # The only v3 types we can rely on here are Proxyless and Enterprise.

                resp = requests.post(
                    "https://api.capmonster.cloud/createTask",
                    json=payload,
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()

                if not (data.get("errorId") == 0 and data.get("taskId")):
                    last_error = f"{data.get('errorCode')} - {data.get('errorDescription')}"
                    logger.warning(
                        f"CapMonster createTask failed for type={task_type}: {last_error}"
                    )
                    continue

                task_id = int(data["taskId"])
                logger.info(
                    f"CapMonster task created type={task_type} task_id={task_id} action={page_action!r}"
                )

                # In practice v3 tasks usually solve in <15s. If a task is still
                # "processing" for too long, it is often stuck. Keep per-task
                # timeout bounded and create a fresh task on retry.
                # Enterprise tasks may be significantly slower than proxyless v3.
                per_task_timeout_s = 300 if "Enterprise" in task_type else 60
                deadline = time.time() + per_task_timeout_s
                poll_n = 0
                while time.time() < deadline:
                    resp = requests.post(
                        "https://api.capmonster.cloud/getTaskResult",
                        json={"clientKey": CAPCHA_APIKEY, "taskId": task_id},
                        timeout=30,
                    )
                    resp.raise_for_status()
                    data = resp.json()

                    if data.get("errorId") != 0:
                        last_error = (
                            f"{data.get('errorCode')} - {data.get('errorDescription')}"
                        )
                        logger.warning(
                            f"CapMonster getTaskResult failed for type={task_type}: {last_error}"
                        )
                        break

                    if data.get("status") != "ready":
                        poll_n += 1
                        if poll_n % 10 == 0:
                            elapsed = int(per_task_timeout_s - (deadline - time.time()))
                            logger.info(
                                f"CapMonster still processing type={task_type} task_id={task_id} elapsed_s~{elapsed}"
                            )
                        time.sleep(3)
                        continue

                    solution = data.get("solution") or {}
                    token = solution.get("gRecaptchaResponse") or solution.get("token")
                    solved_user_agent = solution.get("userAgent")
                    if not token:
                        last_error = "Empty captcha response"
                        logger.warning(
                            f"CapMonster returned empty solution for type={task_type}"
                        )
                        break
                    if solved_user_agent:
                        logger.info(
                            f"CapMonster returned userAgent for type={task_type}: {solved_user_agent}"
                        )
                    return token, solved_user_agent

                # timeout for this task type
                if not last_error:
                    last_error = "Captcha resolution timeout"
                logger.warning(
                    f"CapMonster solve timed out for type={task_type}: {last_error}"
                )

            raise CaptchaError(f"Captcha resolution failed: {last_error}")

        except Exception as exc:
            logger.error(f"Captcha resolving failed: {exc}")
            raise CaptchaError(f"Captcha resolution failed: {exc}")

    def _format_solvecaptcha_proxy(
        self,
        proxy_url: Optional[str],
        proxy_login: Optional[str],
        proxy_password: Optional[str],
    ) -> Tuple[Optional[str], Optional[str]]:
        if not proxy_url:
            return None, None
        parsed = urlparse(proxy_url)
        scheme = (parsed.scheme or "").lower()
        netloc = parsed.netloc or parsed.path
        # Drop creds if someone passed them in the URL.
        if "@" in netloc:
            netloc = netloc.split("@", 1)[1]

        proxytype = "HTTP"
        if scheme in {"socks5", "socks4"}:
            proxytype = scheme.upper()

        if proxy_login and proxy_password:
            return f"{proxy_login}:{proxy_password}@{netloc}", proxytype
        return netloc, proxytype

    def _solve_solvecaptcha_v3(
        self,
        *,
        website_url: str,
        website_key: str,
        page_action: str,
        minimum_score: float,
        enterprise: bool,
        proxy_url: Optional[str],
        proxy_login: Optional[str],
        proxy_password: Optional[str],
        user_agent: Optional[str],
    ) -> Tuple[str, Optional[str]]:
        if not SOLVECAPTCHA_API_KEY:
            raise CaptchaError("SOLVECAPTCHA_API_KEY is not set")

        # SolveCaptcha docs note that scores above ~0.3 are rarely achievable.
        # We keep a sensible default via RECAPTCHA_MIN_SCORE, but do not hard-clamp
        # above 0.3 so it can be tuned if the target strictly requires it.
        try:
            min_score = float(minimum_score)
        except (TypeError, ValueError):
            min_score = 0.3
        if min_score < 0.1:
            min_score = 0.1
        if min_score > 0.9:
            min_score = 0.9

        proxy, proxytype = self._format_solvecaptcha_proxy(
            proxy_url=proxy_url,
            proxy_login=proxy_login,
            proxy_password=proxy_password,
        )

        in_payload = {
            "key": SOLVECAPTCHA_API_KEY,
            "method": "userrecaptcha",
            "googlekey": website_key,
            "pageurl": website_url,
            "json": 1,
            "version": "v3",
            "action": page_action,
            "min_score": str(min_score),
        }
        if enterprise:
            in_payload["enterprise"] = 1
        if proxy:
            in_payload["proxy"] = proxy
            in_payload["proxytype"] = proxytype
        if user_agent:
            in_payload["userAgent"] = user_agent

        resp = requests.post(
            "https://api.solvecaptcha.com/in.php",
            data=in_payload,
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != 1 or not data.get("request"):
            raise CaptchaError(f"SolveCaptcha in.php failed: {data.get('request')}")

        task_id = str(data["request"])
        logger.info(
            f"SolveCaptcha task created task_id={task_id} action={page_action!r} enterprise={enterprise}"
        )

        deadline = time.time() + 180
        while time.time() < deadline:
            r = requests.get(
                "https://api.solvecaptcha.com/res.php",
                params={
                    "key": SOLVECAPTCHA_API_KEY,
                    "action": "get",
                    "id": task_id,
                    "json": 1,
                },
                timeout=30,
            )
            r.raise_for_status()
            data = r.json()
            if data.get("status") == 1 and data.get("request"):
                return str(data["request"]), None
            if (data.get("request") or "").upper() == "CAPCHA_NOT_READY":
                time.sleep(5)
                continue
            raise CaptchaError(f"SolveCaptcha res.php failed: {data.get('request')}")

        raise CaptchaError("SolveCaptcha timeout")
