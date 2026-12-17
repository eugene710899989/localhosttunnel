# Publish Service

[中文文档](README.zh-CN.md)

Expose a local HTTP service through a temporary HTTPS address with a fixed expiration time. Copy this repository anywhere and run it independently of your application.

## Features

- Map a local TCP port to a randomly generated `https://….trycloudflare.com` address.
- Configure the lifetime with `s`, `m`, `h`, or `d`; the default is three days.
- Close the tunnel automatically at its original deadline. Requests, status checks, and application restarts do not extend it.
- Explicitly create a new tunnel to receive a new hostname and a new deadline. The previous tunnel for the same state directory is stopped first.
- Preserve the complete request path, query parameters, request body, and HTTP method.
- Optionally expose only a path prefix without stripping or rewriting that prefix.
- Manage different local ports independently; stop public access without stopping the local service.
- Use the command line or import the Python component.

## Requirements

- macOS or a POSIX environment; the component uses Unix signals and `fcntl`. Windows is not supported.
- [uv](https://docs.astral.sh/uv/) and [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/).
- Python 3.11 or newer. With the launcher, uv prepares a compatible Python environment and installs the Python dependencies.
- An HTTP service already listening on `127.0.0.1:<port>`.

On macOS:

```bash
brew install uv cloudflared
```

Quick Tunnels do not require a Cloudflare account or your own domain.

## Quick start

Clone or download this repository, then enter its directory:

```bash
git clone https://github.com/eugene710899989/publish-service.git
cd publish-service
./tunnel create --port 3000
```

The command starts a background gateway and cloudflared, then prints the public URL and expiration time. You may close the terminal after it returns. The local service must keep running, and the machine must remain online and awake for access to work.

Use a custom lifetime and expose an existing local path:

```bash
./tunnel create --port 3000 --ttl 12h --path /search-mcp-bench
./tunnel list
./tunnel status --port 3000
./tunnel stop --port 3000
```

`list` shows each port's hostname, remaining lifetime, path, and status (`active`, `starting`, `stopped`, or `expired`), sorted by port. Stopped and expired records remain visible with `0s` remaining. Recreating a tunnel for the same port replaces its previous record rather than accumulating history.

Run `./tunnel stop` to select a running tunnel by entering its port, or press Enter to cancel. Use `./tunnel stop --port 3000` to stop a specific port directly.

The local route must already exist. For example:

```text
https://<random-host>.trycloudflare.com/search-mcp-bench/mcp?x=1
                         ↓
http://127.0.0.1:3000/search-mcp-bench/mcp?x=1
```

The prefix is retained. `/search-mcp-bench` and its descendants are allowed; `/`, `/other`, and `/search-mcp-bench-other` return 404. Omit `--path` to expose all paths. If the application uses a base path, its assets and API calls must use that same base path.

## Command reference

```bash
./tunnel create --port PORT [--ttl DURATION] [--path PREFIX] [--state-dir DIRECTORY]
./tunnel list [--state-dir DIRECTORY]
./tunnel status --port PORT [--state-dir DIRECTORY]
./tunnel stop [--port PORT] [--state-dir DIRECTORY]
./tunnel --help
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--port` | Depends on command | Local HTTP service port, from 1 to 65535; required for `create` and `status`, optional for interactive `stop`, omitted for `list` |
| `--ttl` | `3d` | Positive integer followed by `s`, `m`, `h`, or `d`, such as `30m` or `72h`; applied only by `create` |
| `--path` | `/` | Allowed path prefix; paths are forwarded unchanged |
| `--state-dir` | See below | State and log directory identifying one tunnel instance |

`create` always creates a new tunnel. `status` and `stop` never create one. An expired or stopped tunnel is not automatically restarted.

The launcher stores dependencies in `<repository>/.venv/` and tunnel state in `<repository>/.local-tunnel/<port>/`, regardless of the caller's working directory. Each state directory contains `tunnel.json`, `tunnel.log`, and `tunnel.lock`.

Use the same `--state-dir` with all commands when overriding it. Stop active tunnels before moving or deleting their source or state directories.

`list` scans the port state directories under `.local-tunnel/` by default. With `--state-dir`, it shows only the record in that individual directory. Interactive `stop` uses the same scope.

## Install as a command or library

From this repository:

```bash
uv tool install .
local-tunnel create --port 3000 --ttl 3d
local-tunnel status --port 3000
local-tunnel stop --port 3000
```

To install into a Python 3.11+ application environment:

```bash
python -m pip install .
```

After installation, `local-tunnel` and `python -m local_tunnel` are equivalent. With dependencies installed, `python tunnel.py` also works from the source directory. These entry points and the Python API default to `.local-tunnel/<port>/` under the caller's working directory; `--state-dir` or `state_dir` sets an explicit location.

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

## Expiration and transport behavior

The absolute deadline is recorded when Cloudflare registers the connection. Every request is checked by a local gateway, and active requests are bounded by the same deadline. Public responses use `Cache-Control: no-store`. At expiration, the worker revokes access and closes cloudflared. Sleep and disconnection do not pause the deadline; the worker checks it again when the machine resumes.

The gateway validates the public Host and Origin, then forwards the request to the loopback service using its local Host and Origin. Local absolute redirects are translated to the public hostname while keeping their paths. This does not add application authentication: anyone holding the URL can access the exposed routes while it is active.

The hostname is generated by Cloudflare and cannot be customized by this component. The gateway supports HTTP forwarding; WebSocket forwarding is not implemented. Cloudflare Quick Tunnels do not support SSE and provide no uptime guarantee, so a link can stop working before its deadline. See [Cloudflare Quick Tunnel documentation](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/).

No tunnel configuration from other local Named Tunnels is reused. Python environments, state, logs, and build output are excluded from Git.
