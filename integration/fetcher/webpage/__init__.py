"""静态网页和网页资源的公开获取接口。"""

from .client import Webpage, download_resource, fetch_webpage

__all__ = ["Webpage", "download_resource", "fetch_webpage"]
