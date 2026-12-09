"""读取静态 HTML 和二进制资源，跟随 HTTP 重定向。"""

import codecs
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4.dammit import EncodingDetector

from ...config import load_config_section
from ..error import FetchError


@dataclass(frozen=True)
class Webpage:
    """一次网页请求的最终地址、解码正文与实际字符编码。"""

    #: 重定向结束后的地址，可用于解析相对链接。
    url: str
    #: 解码后的 HTML，保留标签及属性。
    html: str
    #: 解码使用的字符集。
    encoding: str


def _timeout(seconds: float | None) -> float:
    """校验请求超时，未指定时使用网页模块的默认配置。

    :param seconds: 单次网络操作的超时秒数。
    :returns: 正的有限秒数。
    :raises ValueError: 超时参数无效。
    """
    if seconds is None:
        seconds = load_config_section("webpage")["timeout_seconds"]
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("网页请求超时须为正数")
    return seconds


def fetch_webpage(
    url: str, *, headers: dict[str, str] | None = None, timeout: float | None = None,
) -> Webpage:
    """获取静态网页，按 BOM、HTTP 字符集、页面声明、UTF-8 的顺序选择编码。

    :param url: HTTP 或 HTTPS 网页地址。
    :param headers: 可选的请求头。
    :param timeout: 超时秒数，默认取网页配置。
    :returns: 原始页面及其最终地址和编码。
    :raises FetchError: 请求失败或页面无法按声明的编码解码。
    """
    try:
        response = httpx.get(url, headers=headers, follow_redirects=True, timeout=_timeout(timeout))
        response.raise_for_status()
        raw = response.content
        if raw.startswith(codecs.BOM_UTF8):
            encoding = "utf-8-sig"
        elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = "utf-16"
        else:
            encoding = response.charset_encoding or EncodingDetector.find_declared_encoding(raw, is_html=True) or "utf-8"
        return Webpage(str(response.url), raw.decode(encoding), encoding)
    except httpx.HTTPStatusError as exc:
        raise FetchError(f"网页请求返回 HTTP {exc.response.status_code}") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise FetchError("网页请求失败") from None
    except (UnicodeError, LookupError):
        raise FetchError("无法按网页声明的字符集解码") from None


def download_resource(
    url: str, destination: Path, *, referer: str | None = None, timeout: float | None = None,
) -> Path:
    """流式下载资源，完整接收后原子替换目标文件。

    :param url: 资源的 HTTP 或 HTTPS 地址。
    :param destination: 调用方指定的本地文件。
    :param referer: 引用该资源的页面地址，可省略。
    :param timeout: 超时秒数，默认取网页配置。
    :returns: 已写入的目标路径。
    :raises FetchError: 请求失败或资源为空、不完整。
    :raises OSError: 无法创建或写入本地文件。
    """
    headers = {"Accept-Encoding": "identity"}
    if referer:
        headers["Referer"] = referer
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as stage:
        candidate = Path(stage) / "resource"
        try:
            with httpx.stream("GET", url, headers=headers, timeout=_timeout(timeout), follow_redirects=True) as response:
                response.raise_for_status()
                with candidate.open("wb") as output:
                    for chunk in response.iter_bytes():
                        output.write(chunk)
                length = response.headers.get("Content-Length")
                if candidate.stat().st_size == 0 or response.status_code == 206:
                    raise FetchError("网页资源为空或仅返回部分内容")
                received = response.num_bytes_downloaded if "Content-Encoding" in response.headers else candidate.stat().st_size
                if length is not None and length != str(received):
                    raise FetchError("网页资源长度不符")
        except httpx.HTTPStatusError as exc:
            raise FetchError(f"资源请求返回 HTTP {exc.response.status_code}") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise FetchError("网页资源下载失败") from None
        candidate.replace(destination)
    return destination
