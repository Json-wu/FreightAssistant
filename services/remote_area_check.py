from __future__ import annotations

import asyncio
import logging
import re
from enum import Enum

import httpx

logger = logging.getLogger(__name__)

REMOTE_AREA_URL = "http://1056sz.kingtrans.cn/WebRasArea?action=getIfRasArea"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_DELAY_SECONDS = 0.5
DEFAULT_COUNTRY = "印度"

# HTML 表格行：偏远类型 + 是否偏远
_ROW_PATTERN = re.compile(
    r'<dl class="ks_dl_table1"[^>]*>(.*?)</dl>',
    re.DOTALL | re.IGNORECASE,
)
_REMOTE_TYPE_PATTERN = re.compile(
    r'<dd style="width:\s*10%;">([^<]+)</dd>',
    re.IGNORECASE,
)
_IS_REMOTE_PATTERN = re.compile(
    r'<dd style="width:\s*8%;"[^>]*>\s*([^<]+?)\s*</dd>',
    re.IGNORECASE,
)


class RemoteAreaStatus(str, Enum):
    """邮编偏远判定结果。"""

    NORMAL = "NORMAL"
    REMOTE_A = "REMOTE_A"
    REMOTE_B = "REMOTE_B"


def _normalize_zipcode(zipcode: str) -> str:
    digits = re.sub(r"\D", "", zipcode or "")
    return digits or zipcode.strip()


def parse_remote_area_html(html: str) -> RemoteAreaStatus:
    """解析 K5 偏远查询 HTML 响应，提取 DB 偏远 A/B 判定。"""
    if not html or "没有偏远信息" in html:
        return RemoteAreaStatus.NORMAL

    db_a_remote = False
    db_b_remote = False

    for row in _ROW_PATTERN.findall(html):
        type_match = _REMOTE_TYPE_PATTERN.search(row)
        remote_match = _IS_REMOTE_PATTERN.search(row)
        if not type_match or not remote_match:
            continue

        remote_type = type_match.group(1).strip()
        remote_flag = remote_match.group(1).strip()

        if remote_flag != "偏远":
            continue

        if "DB偏远A" in remote_type:
            db_a_remote = True
        elif "DB偏远B" in remote_type:
            db_b_remote = True

    if db_a_remote:
        return RemoteAreaStatus.REMOTE_A
    if db_b_remote:
        return RemoteAreaStatus.REMOTE_B
    return RemoteAreaStatus.NORMAL


async def _fetch_remote_area_html(
    client: httpx.AsyncClient,
    zipcode: str,
    *,
    country: str,
    city: str,
) -> str:
    response = await client.post(
        REMOTE_AREA_URL,
        data={
            "country": country,
            "city": city,
            "post": zipcode,
            "clientkind": "",
        },
    )
    response.raise_for_status()
    return response.text


async def check_remote_status(zipcode: str) -> RemoteAreaStatus:
    """查询邮编是否为 DB 偏远 A/B 区域。

    接口不稳定或超时时返回 NORMAL，避免阻塞主流程。
    """
    normalized = _normalize_zipcode(zipcode)
    if not normalized:
        logger.warning("remote_area_check skipped: empty zipcode")
        return RemoteAreaStatus.NORMAL

    timeout = httpx.Timeout(DEFAULT_TIMEOUT_SECONDS)
    last_error: Exception | None = None

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        for attempt in range(DEFAULT_MAX_RETRIES + 1):
            try:
                html = await _fetch_remote_area_html(
                    client,
                    normalized,
                    country=DEFAULT_COUNTRY,
                    city="",
                )
                status = parse_remote_area_html(html)
                logger.info(
                    "remote_area_check zipcode=%s status=%s attempt=%s",
                    normalized,
                    status.value,
                    attempt + 1,
                )
                return status
            except (httpx.HTTPError, asyncio.TimeoutError) as exc:
                last_error = exc
                logger.warning(
                    "remote_area_check failed zipcode=%s attempt=%s error=%s",
                    normalized,
                    attempt + 1,
                    exc,
                )
                if attempt < DEFAULT_MAX_RETRIES:
                    await asyncio.sleep(DEFAULT_RETRY_DELAY_SECONDS * (attempt + 1))

    logger.error(
        "remote_area_check exhausted retries zipcode=%s last_error=%s",
        normalized,
        last_error,
    )
    return RemoteAreaStatus.NORMAL
