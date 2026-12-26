"""只通过 MCP 协议启动与检查独立目录，无需导入调用方工程。"""

import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
GUIDE = "title-cover://design/guide"
TOOLS = {"get_cover_plan", "preview_cover_feed", "save_platform_covers"}


@asynccontextmanager
async def session(work):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-X", "utf8", str(ROOT / "server.py"), "--workspace", str(work)],
        cwd=str(ROOT),
    )
    async with stdio_client(params) as pair, ClientSession(*pair) as client:
        result = await client.initialize()
        assert result.serverInfo.name == "title_cover"
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == TOOLS
        for name, tool in tools.items():
            assert not tool.annotations.openWorldHint
            assert tool.annotations.readOnlyHint == (name != "save_platform_covers")
        assert tools["preview_cover_feed"].inputSchema["required"] == ["plan_id", "slot", "title", "file"]
        assert tools["save_platform_covers"].inputSchema["required"] == ["plan_id", "selected"]
        assert [str(row.uri) for row in (await client.list_resources()).resources] == [GUIDE]
        [resource] = (await client.read_resource(GUIDE)).contents
        assert resource.mimeType == "text/markdown"
        assert resource.text == (ROOT / "标题与封面.md").read_text(encoding="utf8")
        assert all(name in resource.text for name in TOOLS)
        yield client


async def call(client, name, *, error=None, **args):
    result = await client.call_tool(name, args)
    size = len(result.model_dump_json().encode())
    print(name, error or "ok", size)
    assert size < 96000
    assert result.isError == (error is not None), result.content[0].text
    if error:
        assert error in result.content[0].text, result.content[0].text
        return result.content[0].text
    assert result.structuredContent is not None
    assert json.loads(result.content[0].text) == result.structuredContent
    return result.structuredContent
