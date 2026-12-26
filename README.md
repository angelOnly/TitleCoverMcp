# TitleCoverMCP

[本目录技能](.agents/skills/title-cover/SKILL.md) · [改版前后对照](验证/标题封面改版验收.md) · [启动配置](mcp.json) · [常用平台示例](发布平台.example.json) · [定稿清单示例](验证/平台标题封面.example.json) · [服务验收报告](验证/验收报告.md)

独立的标题和封面设计服务，使用 MCP stdio，提供[设计方法](标题与封面.md)、平台计划、实图预览和本地定稿。调用方的创作模型通读作品，决定看点、标题、构图和选用的图片。服务本身不调用语言模型或生图模型，不联网、不读账号、不修改视频、不上传，也不预测点击率。

在本工作区可用 `$title-cover`，例如“先看看同题博主的真实封面，指出我的图漏了什么”或“给这条视频拟一个 B 站标题和封面方案，先不出图”。工作区技能与 VideoGen 引用同一份指南。修改后下次读取即可取得新内容。已有会话若仍保留旧内容，应重读指南。

## 直接接入

本机使用 [mcp.json](mcp.json) 中的 `title_cover`。客户端按需启动 [server.py](server.py)，无需常驻或开放端口。其他项目接入时，在 `args` 末尾追加 `"--workspace"` 和该项目的数据根绝对路径。未指定时使用启动目录。每个服务进程只使用一个数据根，不能在模型的工具参数中切换工作区。

```json
{
  "mcpServers": {
    "title_cover": {
      "command": "E:\\ai\\TitleCoverMCP\\.venv\\Scripts\\python.exe",
      "args": ["-B", "-X", "utf8", "E:\\ai\\TitleCoverMCP\\server.py", "--workspace", "E:\\ai\\VideoGen"]
    }
  }
}
```

这是以 VideoGen 为调用方的示例。其插件构建时已登记同名服务，无需在全局重复添加。独立服务没有导入 VideoGen 的包，其他调用方可以指定自己的工作区。工作目录结构为 `<数据根>/projects/<片名>/`，工程中的图片参数使用工程内相对路径。可选偏好文件见 [发布平台示例](发布平台.example.json)，只有用户指定长期偏好时才在对应数据根保存 `发布平台.json`。

## 从同一会话完成一条片

接入 MCP 时先通过 `resources/read` 读取 `title-cover://design/guide` 的 Markdown 全文。本目录技能也能直接读取[同一文件](标题与封面.md)。平台预览、定稿需要连接服务。只交标题或方向稿时无需图片或视频文件。

创作模型先核对同版作品，再用调用方的联网能力查证事件与最新进展、读观众疑问、打开同题博主的公开封面。分清同题与相邻参考。只拟标题也要查。用户限定材料或来源不可用时，明确能核到哪一步，依据已有证据继续。仅修尺寸或照排锁定稿不重做调研。

围绕同一主线比较新闻争议、切身影响和视觉好奇。先遮住标题检查小图，再单读标题、合看两者并核对正片。只把首选扩展到所需画幅。只要求调研时交案例与出处。用户无需组织测试或填写表格。

下游已有实际发布版本和后台数据时，调用方可按[复盘方法](标题与封面.md#有真实发布数据时再复盘)检查点击和开头留存，供下一次选稿参考。本地预览仅检查显示效果。服务不自动发起独立评审、采集数据或更新线上作品。

下例使用已经存在于本片工程的三张图片。将计划和预览编号换成本次工具的真实返回值。

```json
{"name":"get_cover_plan","arguments":{"project":"projects/还伞核对","platforms":["bilibili","xhs"],"orientation":"landscape"}}
```

按返回的 `slots` 确认主图、宽图和笔记封面。每张候选分别检查，`preview_cover_feed` 返回文字记录和 JPEG 两个内容块。

```jsonl
{"name":"preview_cover_feed","arguments":{"plan_id":"本批编号","slot":"S1","title":"伞已经还了，押金怎么还没退？","file":"主图.png"}}
{"name":"preview_cover_feed","arguments":{"plan_id":"本批编号","slot":"S2","title":"伞已经还了，押金怎么还没退？","file":"宽版.png"}}
{"name":"preview_cover_feed","arguments":{"plan_id":"本批编号","slot":"S3","title":"还伞押金没到账，我先查了这条记录","file":"还伞记录.png"}}
```

在同一会话提交明确选中的版本，核对返回的 `file`、`saved` 和 `missing`。

```json
{"name":"save_platform_covers","arguments":{"plan_id":"本批编号","selected":["V1","V2","V3"]}}
```

## 位置、原图和版本

1. `get_cover_plan` 按本次 `platforms`、工程上次保存的选择、数据根 `发布平台.json` 的顺序选取。传空列表只做通用稿。可选配置只含平台键列表 `platforms` 和按平台键保存的文字偏好 `preferences`。新默认只作用于新选择。没有工程也能查要求，没有选择时返回空平台和位置。`plan_id` 标识一批，只在当前进程可用。`platforms[].id` 标识平台和形式，`slots[].owner` 关联它，`slots[].id` 标识本批位置。超出原有 `fits` 容量时按 `plan_id`、`offset=next_offset` 续接 `json_part`，取全后解析。
2. `preview_cover_feed` 每次接收本批位置编号、完整标题和工程内相对图片路径。校验路径和比例，返回实际宽高、预览编号和模拟图。`single` 是单图，`comparison` 是候选对照，`feed` 表示调用方提供了标为真实参考的邻卡。每屏最多展示六格，当前图占一格，邻卡按 `offset`、`next_offset` 续读，`position` 从 1 起。仅模拟区按字宽折行，`title_clipped` 不改变保存的标题。
3. `save_platform_covers` 在清单锁内按 `selected` 的预览编号核对归属、同版标题和原图摘要。拒绝同位置多选、跨计划选择、覆盖新编辑或使用失效文件。换标题须选中同平台同形式的全部已存位置。可分次保存，`partial` 与 `missing` 只表示本次计划的缺口。文件改变可只重看该项。计划失效用原图重新查计划和预览。

工程根的 `平台标题封面.json` 中，`platforms` 每行含 `id / platform / format / title`，`covers` 每行含 `owner / slot / ratio / file`。按 `owner → id` 关联，位置由 `owner + slot` 唯一确定，同幅图可分属不同平台。`file` 为工程内相对路径。程序在 `.videogen/platform-covers/` 按清单摘要保存选择、偏好、片型、尺寸和图片摘要，重开时检查文件变更。没有对应记录的手改稿保留原文并提示复核。预览不会写盘，定稿不会改动 `发布信息.json`、正片或上传请求。

| 本地选择键 | 平台与形式 | 展示位置和比例 |
|---|---|---|
| `bilibili` | bilibili / video | main 4:3、wide 16:9 |
| `xhs` | xhs / video | note 横片 4:3，竖片或方片 3:4。方向未知返回 `xhs:orientation` |
| `douyin` | douyin / video | vertical 3:4、horizontal 4:3 |
| `shipinhao` | shipinhao / video | profile 3:4、share 4:3 |
| `youtube` | youtube / video | thumbnail 16:9 |
| `youtube_shorts` | youtube / shorts | shorts 9:16 |

这些比例用于本地制作。平台是否允许选用、实际裁切和展示结果要在发布端另核。

## 本机环境与验证

本机已建好独立虚拟环境。重建时可使用 Python 3.11 以上版本，当前实测为 3.13。位置发生变化时同步修改 `mcp.json` 中的绝对路径，再刷新调用方登记的启动信息。

```powershell
Set-Location -LiteralPath E:\ai\TitleCoverMCP
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip check --python .venv\Scripts\python.exe
.\.venv\Scripts\python.exe -B -X utf8 tests\test_platform_covers.py
```

日常回归只需最后一条。测试在临时目录里调用真实 MCP，使用几何图、快照和临时清单。[验收方法](tests/验收.md)区分排版模拟、模型创意判断和真实平台反馈。
