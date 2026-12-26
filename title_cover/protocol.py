"""业务错误由 FastMCP 转为 isError，保留继续操作所需的标识。"""

import base64
import json

from mcp.types import ImageContent, TextContent


class OperationError(ValueError):
    def __init__(self, code: str, stage: str, message: str, recovery: str, **details):
        self.info = dict(
            status="failed", code=code, stage=stage, message=message, recovery=recovery
        )
        self.info.update(details)
        super().__init__(json.dumps(self.info, ensure_ascii=False, default=str))


def fits(result) -> bool:
    # SDK 同时发结构化对象和转义后的文本表示，预留协议字段空间。
    data = result.model_dump_json()
    return (
        len(data.encode())
        + len(json.dumps(result.model_dump_json(indent=2), ensure_ascii=False).encode())
        < 95000
    )


def media_blocks(info, image):
    return [
        TextContent(type="text", text=json.dumps(info, ensure_ascii=False)),
        ImageContent(type="image", data=base64.b64encode(image).decode(), mimeType="image/jpeg"),
    ]
