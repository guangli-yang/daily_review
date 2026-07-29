#!/usr/bin/env python3
"""最小 SMTP 捕获服务 —— 仅供 daily_review 端到端验收使用。

Python 3.12 已移除标准库 smtpd，这里用 asyncio 实现一个最小 SMTP 服务器：
接收邮件并原样写入 capture_dir 下的 <序号>.eml 文件，便于验收脚本断言。

用法:
  python smtp_sink.py <capture_dir> <port>
"""
from __future__ import annotations
import asyncio
import os
import sys

CAPTURE_DIR = sys.argv[1] if len(sys.argv) > 1 else "."
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 12525
HOST = "127.0.0.1"
os.makedirs(CAPTURE_DIR, exist_ok=True)


class SMTPHandler:
    def __init__(self) -> None:
        self.in_data = False
        self.buf: list[str] = []

    async def handle(self, reader, writer) -> None:
        self.in_data = False
        self.buf = []
        writer.write(b"220 mock-smtp ready\r\n")
        await writer.drain()
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                line = line.decode(errors="replace").rstrip("\r\n")

                if self.in_data:
                    if line == ".":
                        self._save()
                        self.in_data = False
                        writer.write(b"250 OK queued\r\n")
                        await writer.drain()
                    else:
                        if line.startswith("."):
                            line = line[1:]
                        self.buf.append(line)
                    continue

                cmd = line.split(" ", 1)[0].upper() if line else ""
                if cmd in ("EHLO", "HELO"):
                    writer.write(b"250-mock\r\n250 OK\r\n")
                elif cmd == "MAIL":
                    writer.write(b"250 OK\r\n")
                elif cmd == "RCPT":
                    writer.write(b"250 OK\r\n")
                elif cmd == "DATA":
                    writer.write(b"354 End data with .\r\n")
                    self.in_data = True
                elif cmd == "QUIT":
                    writer.write(b"221 Bye\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"250 OK\r\n")
                await writer.drain()
        except Exception as e:  # noqa: BLE001
            print(f"[sink] 连接异常: {e}", file=sys.stderr, flush=True)
        finally:
            try:
                writer.close()
            except Exception:
                pass

    def _save(self) -> None:
        existing = [f for f in os.listdir(CAPTURE_DIR) if f.endswith(".eml")]
        path = os.path.join(CAPTURE_DIR, f"{len(existing) + 1:04d}.eml")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(self.buf))
        print(f"[sink] 已捕获邮件 -> {path} ({len(self.buf)} 行)", flush=True)


async def main() -> None:
    server = await asyncio.start_server(
        lambda r, w: SMTPHandler().handle(r, w), HOST, PORT
    )
    print(f"[sink] 监听 {HOST}:{PORT}，邮件写入 {os.path.abspath(CAPTURE_DIR)}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
