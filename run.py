import argparse
import errno
import getpass
import logging
import os
import socket
import sys
from pathlib import Path

import uvicorn

from backend.config import data_folder
from backend.observability.daily import collect
from backend.observability.diagnostics import configure_logging
from backend.observability.store import ModelStats


HOST = "127.0.0.1"
DEFAULT_PORT = 8765
FALLBACK_PORT = 8875
LOG = logging.getLogger("book_assistant.server")


def bind_listener(port):
    candidates = (port,) if port is not None else (DEFAULT_PORT, FALLBACK_PORT, 0)
    for candidate in candidates:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((HOST, candidate))
        except OSError as exc:
            listener.close()
            winerror = getattr(exc, "winerror", None)
            LOG.warning("server.bind_failed host=%s port=%s errno=%s winerror=%s",
                        HOST, candidate, exc.errno, winerror)
            if candidate == candidates[-1] or (
                exc.errno not in {errno.EADDRINUSE, errno.EACCES} and winerror not in {10013, 10048}
            ):
                raise
        else:
            return listener


def main():
    parser = argparse.ArgumentParser(description="启动书页问答")
    parser.add_argument("--port", type=int, help="指定本地端口，留空时优先使用 8765，冲突时自动更换")
    parser.add_argument("--log-level", choices=("debug", "info", "warning", "error"), default="info",
                        help="后端日志级别，排查问题时可使用 debug")
    parser.add_argument("--log-file", type=Path, help="日志文件路径，默认写入项目的 logs 目录")
    parser.add_argument("--log-payloads", action="store_true", help="写入少量脱敏后的问句、回复和书目信息预览")
    parser.add_argument("--no-key-prompt", action="store_true", help="直接启动，通过网页或环境变量配置问答模型")
    parser.add_argument("--collect-model-stats", action="store_true", help="立即统计已结束的日期并退出")
    args = parser.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("端口必须在 0 到 65535 之间")
    log_name = "backend.log" if args.port in {None, DEFAULT_PORT} else f"backend-{args.port}.log"
    log_file = args.log_file or (Path(__file__).resolve().parent / "logs" / log_name)
    configure_logging(args.log_level, log_file, payloads=args.log_payloads)
    if args.collect_model_stats:
        collect(ModelStats(data_folder() / "model-stats.sqlite3"))
        return
    try:
        listener = bind_listener(args.port)
    except OSError as exc:
        code = getattr(exc, "winerror", None) or exc.errno
        if args.port is not None:
            parser.exit(1, f"无法监听 {HOST}:{args.port}（系统错误 {code}）。可重新运行 python run.py 自动选择端口。\n")
        parser.exit(1, f"无法在 {HOST} 启动本地服务（系统错误 {code}）。请检查本机网络权限。\n")
    with listener:
        port = listener.getsockname()[1]
        if not args.no_key_prompt and not os.environ.get("READER_API_KEY", "").strip() and sys.stdin.isatty():
            key = getpass.getpass("OpenAI API 密钥（可留空，启动后可在网页配置问答模型）：").strip()
            if key:
                os.environ["READER_API_KEY"] = key
        LOG.info("server.bound host=%s port=%s requested_port=%s", HOST, port, args.port or "auto")
        print(f"本地书架地址 http://{HOST}:{port}/", flush=True)
        config = uvicorn.Config("backend.app:app", host=HOST, port=port, access_log=False)
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
