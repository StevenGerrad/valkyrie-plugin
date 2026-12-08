"""在当前 Valkyrie 工作区核验或更新 B 站会话。"""
import argparse
import asyncio
import json
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .auth import QrLoginStatus, poll_qr_login, start_qr_login
from .platform import request_json


async def login(root: Path) -> None:
    """展示一次性扫码图片，认证成功后原子保存新会话。"""
    challenge = await start_qr_login()
    temporary = root / ".tmp"
    temporary.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temporary) as directory:
        image = Path(directory) / "login.png"
        image.write_bytes(challenge.image_png)
        print(f"请打开并扫描 {image.resolve()}", flush=True)
        while True:
            await asyncio.sleep(3)
            result = await poll_qr_login(challenge.session)
            if result.status == QrLoginStatus.EXPIRED:
                raise ValueError("二维码已过期，请重新发起登录")
            if result.credential and result.status == QrLoginStatus.AUTHENTICATED:
                session = root / ".sessions"
                session.mkdir(exist_ok=True)
                candidate = Path(directory) / "session.json"
                candidate.write_text(json.dumps(dict(saved_at=datetime.now(timezone.utc).isoformat(),
                    credential=asdict(result.credential))), encoding="utf-8")
                candidate.replace(session / "bilibili.json")
                print("会话已更新")
                return


def main() -> None:
    """从项目工作区运行状态检查或扫码登录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "login"])
    if parser.parse_args().action == "login":
        asyncio.run(login(Path.cwd()))
        return
    response = request_json("https://api.bilibili.com/x/web-interface/nav", "https://www.bilibili.com/")
    if response["code"] or not response["data"]["isLogin"]:
        raise SystemExit(f"未确认登录，平台状态码 {response['code']}")
    print("已登录")


if __name__ == "__main__":
    main()
