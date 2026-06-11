#!/usr/bin/env python3
"""
Telecom Agent campus MCP Server

暴露两个只读工具供外部 AI Agent（Claude Desktop / ChatGPT）调用：
  - get_ddls      : 跨已启用学校聚合 Moodle 作业 DDL
  - get_schedule  : 跨已启用学校聚合 SynapseS 课表

成绩属敏感数据，刻意不通过 MCP 对外暴露。

启动方式：
  stdio 模式（Claude Desktop）：
    python3 mcp_server.py

  HTTP/SSE 模式（ChatGPT Desktop，端口默认 8765）：
    python3 mcp_server.py --http [--port 8765]

Claude Desktop 配置 (~/.claude_desktop_config.json)：
  {
    "mcpServers": {
      "telecom-campus": {
        "command": "python3",
        "args": ["/path/to/telecom-agent/scripts/mcp_server.py"]
      }
    }
  }

ChatGPT Desktop：
  1. 先在终端运行：python3 mcp_server.py --http
  2. 在 ChatGPT Settings → Connectors/Apps 添加 URL：
     http://localhost:8765/sse
"""

import datetime
import sys
from pathlib import Path

# 确保能 import 包内模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.fastmcp import FastMCP

from telecom_agent.campus.synapses import PARIS_TZ

mcp = FastMCP("telecom-campus")


def _enabled_schools(school: str = ""):
    """Resolve cfg.enabled_schools(), optionally narrowed to a single school id."""
    from telecom_agent.config import cfg
    schools = cfg.enabled_schools()
    if school:
        schools = [s for s in schools if s.id == school]
    return schools


def _serialize_ddl(item: dict) -> dict:
    """将一条 Moodle DDL 序列化为 JSON 安全的 dict。"""
    now = datetime.datetime.now(PARIS_TZ)
    return {
        "school":    item["school"],
        "course":    item["course"],
        "name":      item["name"],
        "due":       item["due"].isoformat(),
        "days_left": (item["due"] - now).days,
        "submitted": item.get("submitted", False),
        "url":       item.get("url", ""),
    }


def _serialize_event(ev: dict) -> dict:
    """将一条 SynapseS 课表事件序列化为 JSON 安全的 dict。"""
    return {
        "start":  ev["start"].isoformat(),
        "end":    ev["end"].isoformat(),
        "room":   ev.get("room") or "",
        "school": ev["school"],
        "course": ev.get("description") or ev.get("title") or "",
        "type":   ev.get("type") or "",
    }


@mcp.tool()
def get_ddls(include_past: bool = False, school: str = "") -> list[dict]:
    """
    跨已启用学校聚合 Moodle 作业 DDL，按截止时间升序排列。

    参数：
      include_past : 是否包含已过期/已截止的作业，默认 False
      school       : 仅查询该学校 id（留空表示所有已启用学校）

    返回每条 DDL 的字段：
      school    : 学校 id
      course    : 课程名称
      name      : 作业名称
      due       : 截止时间 (ISO 8601, Europe/Paris)
      days_left : 距截止还有几天（负数表示已过期）
      submitted : 是否已提交
      url       : Moodle 作业页链接
    """
    from telecom_agent.campus.ddl import collect_ddls
    items = collect_ddls(schools=_enabled_schools(school), include_past=include_past)
    return [_serialize_ddl(x) for x in items]


@mcp.tool()
def get_schedule(days: int = 7, school: str = "") -> list[dict]:
    """
    跨已启用学校聚合 SynapseS 课表，按开始时间升序排列。

    参数：
      days   : 从今天起向后查询的天数窗口，默认 7
      school : 仅查询该学校 id（留空表示所有已启用学校）

    返回每条课程事件的字段：
      start  : 开始时间 (ISO 8601, Europe/Paris)
      end    : 结束时间 (ISO 8601, Europe/Paris)
      room   : 教室
      school : 学校 id
      course : 课程名称
      type   : 课程类型（如 CM / TD / TP）
    """
    from telecom_agent.campus.schedule import collect_schedule
    today = datetime.datetime.now(PARIS_TZ).date()
    end = today + datetime.timedelta(days=max(0, days - 1))
    events = collect_schedule(schools=_enabled_schools(school), start=today, end=end)
    return [_serialize_event(e) for e in events]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="以 HTTP/SSE 模式启动（供 ChatGPT Desktop 使用）")
    parser.add_argument("--port", type=int, default=8765, help="HTTP 模式端口（默认 8765）")
    args = parser.parse_args()

    if args.http:
        print(f"启动 HTTP/SSE 模式，监听 http://localhost:{args.port}/sse")
        mcp.settings.port = args.port
        mcp.settings.host = "127.0.0.1"
        mcp.run(transport="sse")
    else:
        mcp.run()
