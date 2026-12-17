# Publish Service

[English](README.md)

将本地 HTTP 服务映射到临时 HTTPS 公网地址，并设置固定有效期。整个仓库可复制到任意位置独立运行，不依赖业务项目。

## 功能

- 指定本地 TCP 端口，生成随机的 `https://….trycloudflare.com` 公网地址。
- 有效期支持 `s`、`m`、`h`、`d`，默认三天。
- 到达原始截止时间后自动关闭；访问、查询状态和重启业务服务均不续期。
- 显式创建新 tunnel 才生成新域名并重新计时；同一状态目录下的旧 tunnel 会先停止。
- HTTP 方法、完整路径、查询参数和请求体原样转发。
- 可限制只开放某个路径前缀，不剥离或改写前缀。
- 不同本地端口独立管理；关闭公网入口不停止本地业务服务。
- 支持命令行和 Python 组件调用。

## 环境要求

- macOS 或 POSIX 环境；组件使用 Unix 信号和 `fcntl`，不支持 Windows。
- 安装 [uv](https://docs.astral.sh/uv/) 和 [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)。
- Python 3.11 及以上；使用启动脚本时，uv 会准备兼容的 Python 环境并安装 Python 依赖。
- 本地 HTTP 服务已监听 `127.0.0.1:<端口>`。

macOS 安装命令：

```bash
brew install uv cloudflared
```

Quick Tunnel 不需要 Cloudflare 账号或自有域名。

## 快速使用

克隆或下载本仓库后，进入目录：

```bash
git clone https://github.com/eugene710899989/publish-service.git
cd publish-service
./tunnel create --port 3000
```

命令会在后台启动网关和 cloudflared，输出公网链接与到期时间后返回。返回后可以关闭终端。本地业务服务需要持续运行，机器需要保持在线、唤醒，公网才能访问。

自定义有效期，并开放本地已存在的路径：

```bash
./tunnel create --port 3000 --ttl 12h --path /search-mcp-bench
./tunnel list
./tunnel status --port 3000
./tunnel stop --port 3000
```

`list` 按端口列出域名、剩余有效期、path 和 status（`active`、`starting`、`stopped`、`expired`）。已关闭或已到期的记录仍会显示，剩余有效期为 `0s`；同端口重新创建时覆盖旧记录，不累积历史。

运行 `./tunnel stop` 可从运行中的列表输入端口选择关闭，直接回车取消；也可用 `./tunnel stop --port 3000` 直接关闭指定端口。

该路径必须已在本地服务中存在。例如：

```text
https://<随机域名>.trycloudflare.com/search-mcp-bench/mcp?x=1
                         ↓
http://127.0.0.1:3000/search-mcp-bench/mcp?x=1
```

前缀会保留。允许访问 `/search-mcp-bench` 及其子路径；访问 `/`、`/other`、`/search-mcp-bench-other` 返回 404。不传 `--path` 则开放所有路径。使用路径前缀的应用，其静态资源和 API 请求也应使用相同前缀。

## 命令与参数

```bash
./tunnel create --port PORT [--ttl DURATION] [--path PREFIX] [--state-dir DIRECTORY]
./tunnel list [--state-dir DIRECTORY]
./tunnel status --port PORT [--state-dir DIRECTORY]
./tunnel stop [--port PORT] [--state-dir DIRECTORY]
./tunnel --help
```

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--port` | 视命令而定 | 本地 HTTP 服务端口，范围 1～65535；`create`、`status` 必填，`stop` 可交互选择，`list` 无需指定 |
| `--ttl` | `3d` | 正整数加 `s`、`m`、`h`、`d`，例如 `30m`、`72h`；仅创建时生效 |
| `--path` | `/` | 允许访问的路径前缀；转发时路径不变 |
| `--state-dir` | 见下文 | 状态和日志目录，同一目录标识同一个 tunnel 实例 |

`create` 每次都会新建 tunnel；`status` 和 `stop` 不会创建 tunnel。到期或停止后不会自动重建。

使用 `./tunnel` 时，依赖安装在 `<仓库>/.venv/`，状态保存在 `<仓库>/.local-tunnel/<端口>/`，与调用时所在目录无关。每个状态目录包含 `tunnel.json`、`tunnel.log`、`tunnel.lock`。

如指定 `--state-dir`，创建、查询、停止必须使用同一目录。移动或删除源码目录、状态目录前，请先停止运行中的 tunnel。

`list` 默认扫描 `.local-tunnel/` 下的端口状态目录；指定 `--state-dir` 时只显示该独立目录中的记录，交互式 `stop` 也使用同一范围。

## 安装为命令或组件

在仓库目录内执行：

```bash
uv tool install .
local-tunnel create --port 3000 --ttl 3d
local-tunnel status --port 3000
local-tunnel stop --port 3000
```

安装到已有 Python 3.11+ 业务环境：

```bash
python -m pip install .
```

安装后，`local-tunnel` 与 `python -m local_tunnel` 等价。依赖已安装时，也可在源码目录使用 `python tunnel.py`。这些入口及 Python API 默认使用调用时所在目录下的 `.local-tunnel/<端口>/`，可通过 `--state-dir` 或 `state_dir` 显式指定位置。

```python
from local_tunnel import Tunnel

tunnel = Tunnel(
    3000,
    ttl_seconds=3 * 24 * 60 * 60,
    path="/search-mcp-bench",
    state_dir="./.local-tunnel/3000",
)
info = tunnel.create()
print(info["url"])
print(tunnel.status())
tunnel.stop()
```

## 有效期与传输行为

Cloudflare 连接注册成功时记录绝对截止时间。独立网关逐请求校验有效期，进行中的请求也受同一截止时间约束。公网响应使用 `Cache-Control: no-store`。到期后后台进程撤销访问并关闭 cloudflared。睡眠、断网不暂停计时，机器恢复后会再次检查截止时间。

网关校验公网 Host 和 Origin，再使用本机 Host 和 Origin 转发给回环服务。本机绝对重定向地址会替换成公网域名，路径保持不变。组件不提供业务登录鉴权：持有链接的人在有效期内可以访问已开放的路径。

域名由 Cloudflare 随机生成，组件不支持自定义域名。网关支持 HTTP 转发，尚未实现 WebSocket 转发。Cloudflare Quick Tunnel 不支持 SSE，也没有可用性保证，因此链接可能在截止时间之前中断。参见 [Cloudflare Quick Tunnel 文档](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/)。

组件不复用本机其他 Named Tunnel 的配置。Python 环境、状态、日志和构建产物均不提交到 Git。
