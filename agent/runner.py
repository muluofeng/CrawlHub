"""执行子进程入口：python -m agent.runner （由 agent.main 启动，参数通过环境变量传入）。

退出码约定：0 成功并已上报；2 失败并已上报；3 执行尝试已失效（不上报）；其他 = 崩溃（由 Agent 补报 crash）。
"""
import asyncio
import inspect
import json
import os
import sys
import time
import traceback
from pathlib import Path

import httpx

from agent.capabilities import load_plugin
from agent.sdk.context import AttemptInvalid, Context, PluginError


PROXY_MARKS = ("ERR_PROXY", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_SOCKS", "ProxyError", "407 Proxy Authentication")


def classify(e: BaseException, proxied: bool = False) -> str:
    """把未捕获异常归类为错误类型，决定是否重试。proxied：这次运行绑定了代理。"""
    name = type(e).__name__
    if isinstance(e, httpx.ProxyError) or any(m in f"{name}: {e}" for m in PROXY_MARKS):
        return "proxy_error"                # 账号绑定的代理连不上：控制中心会换号，不算网络抖动
    if proxied and isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        return "proxy_error"                # 走代理时直接连的只有代理本身：连不上就是代理挂了
    if isinstance(e, (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError)) or name == "TimeoutError":
        return "timeout"
    if isinstance(e, (httpx.TransportError, ConnectionError)):
        return "network"
    return "error"


def main() -> int:
    env = os.environ
    ctx = Context(server=env["CRAWLHUB_SERVER"], token=env["CRAWLHUB_TOKEN"],
                  attempt_id=int(env["CRAWLHUB_ATTEMPT_ID"]), run_id=int(env["CRAWLHUB_RUN_ID"]),
                  params=json.loads(env.get("CRAWLHUB_PARAMS") or "{}"),
                  data_dir=Path(env["CRAWLHUB_DATA_DIR"]), headless=env.get("CRAWLHUB_HEADLESS", "1") == "1")
    plugin_name = env["CRAWLHUB_PLUGIN"]
    try:
        try:
            mod = load_plugin(plugin_name)
        except LookupError:
            time.sleep(1.5)                 # 刚好碰上远程更新替换插件目录：稍等再找一次
            mod = load_plugin(plugin_name)
        shown = {k: v for k, v in ctx.params.items() if not k.startswith("_")}  # _recipe、_proxy 等内部参数不打印
        if ctx.proxy:
            # 本进程里的 httpx / requests 都读这几个环境变量，插件不用改代码就走代理；和控制中心的通信不受影响
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
                os.environ[k] = ctx.proxy
            from agent.sdk.browser import mask_proxy
            ctx.log(f"这个账号绑定了代理，浏览器和接口请求都走 {mask_proxy(ctx.proxy)}")
        ctx.log(f"开始执行插件 {plugin_name} v{mod.META.get('version', '?')}，参数：{json.dumps(shown, ensure_ascii=False)}")
        res = mod.run(ctx, ctx.params)
        if inspect.isawaitable(res):
            asyncio.run(res)
        ctx.log("插件执行完成")
        ctx.finish("success")
        return 0
    except AttemptInvalid:
        print("@@WARN@@执行尝试已失效，停止执行", flush=True)
        return 3
    except PluginError as e:
        ctx.log(f"[{e.error_type}] {e}", "ERROR")
        ctx.finish("failed", e.error_type, str(e))
        return 2
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        try:
            ctx.finish("failed", classify(e, bool(ctx.proxy)), f"{type(e).__name__}: {e}")
        except AttemptInvalid:
            return 3
        return 2


if __name__ == "__main__":
    sys.exit(main())
