"""命令行入口：python -m local_tunnel。"""

import argparse
import re

from .manager import Tunnel, display


def duration(value: str) -> int:
    match = re.fullmatch(r"([1-9][0-9]*)(s|m|h|d)", value)
    if not match:
        raise argparse.ArgumentTypeError("有效期格式为正整数加 s/m/h/d，例如 30m、72h、3d")
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]


def main():
    parser = argparse.ArgumentParser(description="将本地 HTTP 服务映射到有固定有效期的公网地址，路径原样转发")
    parser.add_argument("action", choices=["create", "status", "stop", "_worker"])
    parser.add_argument("--port", type=int, required=True, help="本地服务端口")
    parser.add_argument("--ttl", type=duration, default=259200, help="有效期，默认 3d，仅创建时生效")
    parser.add_argument("--path", default="/", help="允许访问的本地路径前缀，默认 /，不改写路径")
    parser.add_argument("--state-dir", help="独立状态目录，默认当前目录的 .local-tunnel/<端口>")
    parser.add_argument("--id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    tunnel = Tunnel(args.port, ttl_seconds=args.ttl, path=args.path, state_dir=args.state_dir)
    if args.action == "_worker":
        if not args.id:
            parser.error("后台进程缺少实例标识")
        tunnel.run_worker(args.id)
    else:
        display(getattr(tunnel, args.action)())


if __name__ == "__main__":
    main()
