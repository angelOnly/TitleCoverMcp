"""真实 stdio，所有图片、设置和清单都在独立临时工程。"""

import asyncio
import base64
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from mcp_client import call, session

PROJECT = "projects/显存实验"
B_TITLE = "同一张显卡，为什么 8K 能跑、32K 就爆显存？"
X_TITLE = "本地模型爆显存？先查上下文"
DEFAULTS = {"platforms": ["bilibili", "xhs"],
            "preferences": {"bilibili": "同条件对照", "xhs": "设置入口"}}


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def fixture(work):
    root = work / PROJECT
    files = [
        ("bilibili/主图.jpg", (1440, 1080), "red"),
        ("bilibili/宽版.jpg", (1920, 1080), "blue"),
        ("xhs/笔记.jpg", (1440, 1080), "green"),
        ("xhs/返修.png", (400, 300), "yellow"),
        ("xhs/竖图.webp", (300, 400), "purple"),
        ("shorts/全屏.jpg", (270, 480), "orange"),
    ]
    for file, size, color in files:
        path = root / "交付/封面" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, color).save(path)
    return [f"交付/封面/{file}" for file, _, _ in files]


async def preview(client, plan, slot, title, file, error=None, **other):
    args = dict(plan_id=plan["plan_id"], slot=slot, title=title, file=file, **other)
    if error:
        return await call(client, "preview_cover_feed", **args, error=error)
    result = await client.call_tool("preview_cover_feed", args)
    assert not result.isError, result.content[0]
    assert [c.type for c in result.content] == ["text", "image"]
    assert len(result.model_dump_json().encode()) < 600_000
    info = json.loads(result.content[0].text)
    image = Image.open(BytesIO(base64.b64decode(result.content[1].data)))
    image.load()
    assert image.format == "JPEG" and info["slot"] == slot
    return info, image


async def save(client, plan, *views, error=None):
    return await call(client, "save_platform_covers", plan_id=plan["plan_id"],
                      selected=[v["preview_id"] for v in views], error=error)


async def plans(work, client):
    defaults = work / "发布平台.json"
    common = await call(client, "get_cover_plan")
    assert all(common[k] == [] for k in ("platforms", "slots", "missing", "existing"))
    assert not defaults.exists()
    write(defaults, DEFAULTS)
    blank = await call(client, "get_cover_plan", platforms=[])
    assert blank["platforms"] == []
    text_only = await call(client, "get_cover_plan", platforms=["bilibili"])
    await preview(client, text_only, "S1", B_TITLE, "主图.jpg", "missing_project")
    unknown = await call(client, "get_cover_plan", project="projects/仅标题")
    assert unknown["missing"] == ["xhs:orientation"] and len(unknown["slots"]) == 2
    assert not (work / "projects/仅标题").exists()
    await call(client, "get_cover_plan", project="projects/../越界", error="invalid_path")
    await call(client, "get_cover_plan", platforms=["xhs", "xhs"], error="duplicate_selection")
    await call(client, "get_cover_plan", platforms=["unknown"], error="validation error")
    for orientation, ratio in [("landscape", "4:3"), ("portrait", "3:4"), ("square", "3:4")]:
        plan = await call(client, "get_cover_plan", orientation=orientation,
                          platforms=["xhs", "douyin", "shipinhao", "youtube", "youtube_shorts"])
        assert [s["ratio"] for s in plan["slots"]] == [ratio, "3:4", "4:3", "3:4", "4:3", "16:9", "9:16"]
        assert [v["format"] for v in plan["platforms"][-2:]] == ["video", "shorts"]
        assert not plan["missing"]
    assert read(defaults) == DEFAULTS
    write(defaults, {"platforms": ["missing"]})
    await call(client, "get_cover_plan", error="invalid_record")
    assert not (await call(client, "get_cover_plan", platforms=[]))["platforms"]
    defaults.write_text('{"platforms":[],"platforms":[]}', encoding="utf8")
    await call(client, "get_cover_plan", error="invalid_record")
    write(defaults, DEFAULTS)


async def example(work, client):
    main, wide, note, edit, vertical, _ = fixture(work)
    root = work / PROJECT
    common = root / "发布信息.json"
    manifest = root / "平台标题封面.json"
    write(common, {"title": "公共稿", "script": "正文\n完整尾部\n", "covers": {"4:3": "公共.png"}})
    before = common.read_bytes()
    plan = await call(client, "get_cover_plan", project=PROJECT, orientation="landscape")
    assert [v["preference"] for v in plan["platforms"]] == ["同条件对照", "设置入口"]
    assert [(s["id"], s["owner"], s["slot"], s["ratio"]) for s in plan["slots"]] == [
        ("S1", "P1", "main", "4:3"), ("S2", "P1", "wide", "16:9"), ("S3", "P2", "note", "4:3")]
    assert plan["existing"] == plan["missing"] == []
    assert not manifest.exists() and not (root / ".videogen").exists()
    first, red = await preview(client, plan, "S1", B_TITLE, main)
    second, _ = await preview(client, plan, "S2", B_TITLE, wide)
    third, green = await preview(client, plan, "S3", X_TITLE, note)
    assert first["width"] == 1440 and first["height"] == 1080
    assert second["width"] == 1920 and second["height"] == 1080
    assert first["layout"] == third["layout"] == "single"
    assert red.getpixel((90, 90))[0] > 235 and green.getpixel((90, 90))[1] > 110
    assert not manifest.exists() and not (root / ".videogen").exists()
    wrong, _ = await preview(client, plan, "S2", B_TITLE + "改", wide)
    await save(client, plan, first, wrong, error="title_conflict")
    await save(client, plan, first, first, error="duplicate_selection")
    await save(client, plan, error="invalid_selection")
    await preview(client, plan, "S1", B_TITLE, wide, "invalid_media")
    await preview(client, plan, "S5", B_TITLE, wide, "invalid_slot")
    await preview(client, plan, "S1", "  ", main, "实际标题")
    for path in ["../别片/图片.jpg", str(root / main), "https://example.com/a.png", "没图.jpg"]:
        await preview(client, plan, "S1", B_TITLE, path, "invalid_path")
    await preview(client, plan, "S1", B_TITLE, main, "invalid_path",
                  neighbors=[dict(title="邻卡", file="../别片/图片.jpg")])
    assert not manifest.exists()
    other = await call(client, "get_cover_plan", project=PROJECT, orientation="landscape")
    stale, _ = await preview(client, other, "S1", "另一个标题", main)
    await save(client, other, first, error="invalid_selection")
    assert (await save(client, plan, first))["missing"] == ["S2", "S3"]
    assert len(read(manifest)["platforms"]) == 1
    await save(client, other, stale, error="stale_plan")
    await save(client, plan, wrong, error="title_conflict")
    partial = await call(client, "get_cover_plan", project=PROJECT)
    assert partial["missing"] == ["S2", "S3"]
    done = await save(client, plan, first, second, third)
    assert done == dict(status="saved", file=f"{PROJECT}/平台标题封面.json",
                        saved=["S1", "S2", "S3"], missing=[])
    saved = read(manifest)
    assert saved == {
        "platforms": [dict(id="P1", platform="bilibili", format="video", title=B_TITLE),
                      dict(id="P2", platform="xhs", format="video", title=X_TITLE)],
        "covers": [dict(owner="P1", slot="main", ratio="4:3", file=main),
                   dict(owner="P1", slot="wide", ratio="16:9", file=wide),
                   dict(owner="P2", slot="note", ratio="4:3", file=note)],
    }
    mtime = manifest.stat().st_mtime_ns
    assert (await save(client, plan, first, second, third)) == done
    assert manifest.stat().st_mtime_ns == mtime
    write(work / "发布平台.json", {"platforms": ["shipinhao"], "preferences": {"xhs": "改了偏好"}})
    current = await call(client, "get_cover_plan", project=PROJECT)
    assert current["platforms"] == plan["platforms"] and current["slots"] == plan["slots"]
    assert [row["width"] for row in current["existing"]] == [1440, 1920, 1440]
    change = await call(client, "get_cover_plan", project=PROJECT, platforms=["xhs"])
    assert change["platforms"] == plan["platforms"][1:]
    chosen, _ = await preview(client, change, "S1", X_TITLE, edit)
    Image.new("RGB", (400, 300), "black").save(root / edit)
    await save(client, change, chosen, error="file_changed")
    assert read(manifest) == saved
    chosen, _ = await preview(client, change, "S1", X_TITLE, edit)
    await save(client, change, chosen)
    saved["covers"][2]["file"] = edit
    assert read(manifest) == saved
    orientation = await call(client, "get_cover_plan", project=PROJECT, orientation="square")
    assert orientation["missing"] == ["S3"] and orientation["existing"][2]["issues"] == ["ratio_changed"]
    chosen, _ = await preview(client, orientation, "S3", X_TITLE, vertical)
    await save(client, orientation, chosen)
    assert (await call(client, "get_cover_plan", project=PROJECT))["slots"][2]["ratio"] == "3:4"
    assert common.read_bytes() == before
    assert not (root / ".videogen/drafts").exists()
    return orientation


async def revisions(work, client, prior):
    manifest = work / PROJECT / "平台标题封面.json"
    data = read(manifest)
    main = work / PROJECT / data["covers"][0]["file"]
    second = data["covers"][1]["file"]
    await call(client, "save_platform_covers", plan_id=prior["plan_id"], selected=["V1"], error="expired_plan")
    plan = await call(client, "get_cover_plan", project=PROJECT)
    assert not plan["missing"] and len(plan["existing"]) == 3
    Image.new("RGB", (400, 300), "black").save(main)
    changed = await call(client, "get_cover_plan", project=PROJECT)
    assert changed["existing"][0]["issues"] == ["file_changed"] and changed["missing"] == ["S1"]
    main.unlink()
    missing = await call(client, "get_cover_plan", project=PROJECT)
    assert missing["existing"][0]["issues"] == ["missing_file"] and missing["missing"] == ["S1"]
    checked, _ = await preview(client, plan, "S2", B_TITLE, second)
    data["platforms"][0]["title"] = "用户刚改过的标题"
    write(manifest, data)
    await save(client, plan, checked, error="stale_plan")
    assert read(manifest) == data
    changed = await call(client, "get_cover_plan", project=PROJECT)
    assert changed["existing"][1]["title"] == "用户刚改过的标题"
    assert "unverified" in changed["existing"][1]["issues"]
    data["covers"][1]["file"] = "../其他工程/宽版.jpg"
    write(manifest, data)
    await call(client, "get_cover_plan", project=PROJECT, error="invalid_path")


async def feed(work, client):
    project = "projects/换位"
    root = work / project
    root.mkdir()
    for color in ["red", "blue", "green"]:
        Image.new("RGB", (400, 300), color).save(root / (color + ".png"))
    title = "保留  空格\n" + "这是原字与标点，“条件不变”。" * 1500 + "末尾原样保留！\n"
    plan = await call(client, "get_cover_plan", project=project, platforms=["xhs"], orientation="landscape")
    items = [dict(file="blue.png", title="对照")]
    other, _ = await preview(client, plan, "S1", title, "red.png", neighbors=items)
    assert other["layout"] == "comparison"
    items[0]["kind"] = "reference"
    left, a = await preview(client, plan, "S1", title, "red.png", neighbors=items)
    right, b = await preview(client, plan, "S1", title, "red.png", neighbors=items, position=2)
    assert left["layout"] == "feed" and right["position"] == 2
    assert a.getpixel((60, 90))[0] > 245 and b.getpixel((60, 90))[2] > 245
    assert "title_clipped" in left["issues"]
    await preview(client, plan, "S1", title, "red.png", "position", neighbors=items, position=3)
    many = items * 13
    offset = 0
    while True:
        row, _ = await preview(client, plan, "S1", title, "red.png", neighbors=many, offset=offset)
        assert row["offset"] == offset and row["total"] == len(many)
        offset += row["shown"]
        if row["next_offset"] is None:
            break
        assert row["next_offset"] == offset
    assert offset == len(many)
    await save(client, plan, right)
    assert read(root / "平台标题封面.json")["platforms"][0]["title"] == title
    part = await call(client, "get_cover_plan", project=project)
    text = ""
    while True:
        assert part["offset"] == len(text)
        text += part["json_part"]
        if part["next_offset"] is None:
            break
        part = await call(client, "get_cover_plan", plan_id=part["plan_id"], offset=part["next_offset"])
    assert json.loads(text)["existing"][0]["title"] == title


async def resume(work, client):
    """先选后一个平台，重开后补第一个，并在不触碰另一个平台的前提下换标题。"""
    project = "projects/按平台分次"
    root = work / project
    root.mkdir()
    for name, size in [("笔记", (80, 60)), ("主图", (80, 60)), ("宽图", (160, 90))]:
        Image.new("RGB", size, "green" if name == "笔记" else "blue").save(root / f"{name}.png")
    write(work / "发布平台.json", DEFAULTS)
    plan = await call(client, "get_cover_plan", project=project, orientation="landscape")
    note, _ = await preview(client, plan, "S3", X_TITLE, "笔记.png")
    result = await save(client, plan, note)
    assert result["status"] == "partial" and result["missing"] == ["S1", "S2"]
    manifest = root / "平台标题封面.json"
    first = read(manifest)
    assert [v["id"] for v in first["platforms"]] == ["P2"]
    write(work / "发布平台.json", {"platforms": ["unknown"]})
    again = await call(client, "get_cover_plan", project=project)
    assert again["platforms"] == plan["platforms"] and again["slots"] == plan["slots"]
    assert again["missing"] == ["S1", "S2"]
    primary, _ = await preview(client, again, "S1", B_TITLE, "主图.png")
    wide, _ = await preview(client, again, "S2", B_TITLE, "宽图.png")
    assert (await save(client, again, primary, wide))["status"] == "saved"
    new_title = "  同一台电脑，改了上下文以后发生了什么？  "
    a, _ = await preview(client, again, "S1", new_title, "主图.png")
    b, _ = await preview(client, again, "S2", new_title, "宽图.png")
    await save(client, again, a, error="title_conflict")
    assert (await save(client, again, a, b))["status"] == "saved"
    last = read(manifest)
    assert first["platforms"][0] in last["platforms"] and first["covers"][0] in last["covers"]
    assert {v["id"]: v["title"] for v in last["platforms"]} == {"P1": new_title, "P2": X_TITLE}
    assert not (root / "发布信息.json").exists()
    write(work / "发布平台.json", DEFAULTS)


async def all_positions(work, client):
    project = "projects/所有展示位置"
    root = work / project
    root.mkdir()
    plan = await call(client, "get_cover_plan", project=project, orientation="portrait",
                      platforms=["bilibili", "xhs", "douyin", "shipinhao", "youtube", "youtube_shorts"])
    selected = []
    for i, slot in enumerate(plan["slots"]):
        x, y = map(int, slot["ratio"].split(":"))
        image = Image.new("RGB", (x * 60, y * 60), (i * 25, 150, 180))
        file = slot["slot"] + ".png"
        image.save(root / file)
        view, _ = await preview(client, plan, slot["id"], "标题 " + slot["owner"], file)
        assert view["width"] == image.width and view["height"] == image.height
        selected.append(view)
    assert len(selected) == 9 and (await save(client, plan, *selected))["status"] == "saved"
    data = read(root / "平台标题封面.json")
    assert len(data["platforms"]) == 6 and len({r["file"] for r in data["covers"]}) == 9
    assert [(v["platform"], v["format"]) for v in data["platforms"][-2:]] == [
        ("youtube", "video"), ("youtube", "shorts")]
    reopened = await call(client, "get_cover_plan", project=project)
    assert not reopened["missing"] and len(reopened["existing"]) == 9


async def verify(work):
    async with session(work) as client:
        await plans(work, client)
        prior = await example(work, client)
        await feed(work, client)
        await resume(work, client)
        await all_positions(work, client)
    async with session(work) as client:
        await revisions(work, client, prior)
    print("平台计划、图文预览、独立定稿、回读和返修通过")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="videogen-platforms-") as folder:
        asyncio.run(verify(Path(folder)))
