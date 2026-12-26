"""独立标题与封面 MCP。由调用方按工作区启动 stdio 进程，不监听网络端口。"""

import argparse
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from title_cover.cover_feed import preview_cover_feed
from title_cover.platform_covers import get_cover_plan, save_platform_covers

GUIDE = Path(__file__).resolve().with_name("标题与封面.md")
server = FastMCP("title_cover", log_level="WARNING")
read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
write = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=False)


@server.resource("title-cover://design/guide", name="标题与封面", mime_type="text/markdown")
def design_guide() -> str:
    """标题、封面、平台差异、选图和返修方法。由调用方依据同版作品作创意判断。"""
    return GUIDE.read_text(encoding="utf8")


server.add_tool(get_cover_plan, annotations=read)
server.add_tool(preview_cover_feed, annotations=read, structured_output=False)
server.add_tool(save_platform_covers, annotations=write)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd(),
                        help="包含 projects/ 的本地数据根，默认使用启动目录。")
    workspace = parser.parse_args().workspace.resolve()
    if not workspace.is_dir():
        parser.error(f"数据根不存在或不是目录：{workspace}")
    if not GUIDE.is_file():
        parser.error(f"缺少设计方法：{GUIDE}")
    os.chdir(workspace)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
