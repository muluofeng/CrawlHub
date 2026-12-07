"""测试插件：输出若干条结果，用于验证调度闭环（领取、日志、结果、取消、重试）。"""
import asyncio

META = {
    "name": "echo",
    "title": "调度测试（测试用）",
    "version": "1.1.0",
    "capabilities": [],
    "slot": "none",
    "params": {
        "message": {"label": "输出内容", "default": "hello", "desc": "输出内容"},
        "count": {"label": "结果条数", "default": 3, "desc": "结果条数"},
        "sleep": {"label": "间隔秒数", "default": 1, "desc": "每条间隔秒数"},
        "fail": {"label": "模拟失败", "default": "", "desc": "填错误类型则以该类型失败，如 network"},
        "skip": {"label": "跳过序号", "default": "", "desc": "跳过这些序号（逗号分隔），用来模拟删除，如 2"},
        "note": {"label": "备注", "default": "", "desc": "附加到每条结果的备注，改了它用来模拟修改"},
    },
    "fields": {"message": "内容", "index": "序号"},
}


async def run(ctx, params):
    n = int(params.get("count", 3))
    skip = {int(x) for x in str(params.get("skip") or "").replace("，", ",").split(",") if x.strip()}
    for i in range(n):
        if i in skip:
            continue
        ctx.log(f"第 {i + 1}/{n} 条")
        ctx.save_items([{"platform": "echo", "item_type": "message", "item_key": f"{params.get('message')}-{i}",
                         "keyword": params.get("message"),
                         "data": {"message": params.get("message"), "index": i, "note": params.get("note") or ""}}])
        await asyncio.sleep(float(params.get("sleep", 1)))
    if params.get("fail"):
        ctx.fail(params["fail"], "按参数要求模拟失败")
    ctx.mark_complete(True)   # 按参数输出完所有条数 = 完整采完
