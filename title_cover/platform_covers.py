"""本地平台标题与封面。计划和候选只在当前 MCP 会话内有效，定稿可跨会话复核。"""

import hashlib
import json
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError

from .protocol import OperationError, fits
from .storage import fingerprint, is_redirect, project_path, read_record, record_lock, write_record

Target = Literal["bilibili", "xhs", "douyin", "shipinhao", "youtube", "youtube_shorts"]
Orientation = Literal["landscape", "portrait", "square"]
MANIFEST = "平台标题封面.json"
DEFAULTS = "发布平台.json"


def _positions(key, orientation):
    """本地制作位置。未指定小红书片型时，保留平台，暂不分配画幅。"""
    if key == "xhs":
        if not orientation:
            return {}
        return {"note": "4:3" if orientation == "landscape" else "3:4"}
    return {
        "bilibili": {"main": "4:3", "wide": "16:9"},
        "douyin": {"vertical": "3:4", "horizontal": "4:3"},
        "shipinhao": {"profile": "3:4", "share": "4:3"},
        "youtube": {"thumbnail": "16:9"},
        "youtube_shorts": {"shorts": "9:16"},
    }[key]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Settings(Record):
    platforms: list[Target] = Field(default_factory=list)
    preferences: dict[Target, str] = Field(default_factory=dict)


class Version(Record):
    id: str = Field(pattern=r"^P[1-9]\d*$")
    platform: Literal["bilibili", "xhs", "douyin", "shipinhao", "youtube"]
    format: Literal["video", "shorts"]

    @property
    def key(self):
        return "youtube_shorts" if self.format == "shorts" else self.platform


class Requirement(Version):
    preference: str


class Title(Version):
    title: str


class Location(Record):
    owner: str
    slot: str
    ratio: str


class Slot(Location):
    id: str


class Cover(Location):
    file: str


class Manifest(Record):
    platforms: list[Title]
    covers: list[Cover]


class Picture(Record):
    sha256: str
    width: int
    height: int


class Evidence(Record):
    """与清单同版的内部记录。保留原选择，便于补做未交付的平台。"""

    settings: Settings
    orientation: Orientation | None
    pictures: dict[str, Picture]


class Existing(Record):
    slot: str
    file: str
    title: str
    issues: list[str]
    width: int | None = None
    height: int | None = None


class PlanPage(BaseModel):
    plan_id: str
    platforms: list[Requirement]
    slots: list[Slot]
    existing: list[Existing]
    missing: list[str]


class PlanPart(BaseModel):
    plan_id: str
    offset: int
    next_offset: int | None
    json_part: str


class PlanResult(RootModel[PlanPage | PlanPart]):
    # 两种回包均直接返回对象，避免 FastMCP 为联合类型额外包一层 result。
    model_config = ConfigDict(json_schema_extra={"type": "object"})


class SaveResult(BaseModel):
    status: Literal["saved", "partial"]
    file: str
    saved: list[str]
    missing: list[str]


@dataclass
class Preview:
    slot: Slot
    title: str
    file: str
    picture: Picture


@dataclass
class Plan:
    project: str | None
    page: PlanPage
    manifest: Manifest
    evidence: Evidence
    revision: tuple[str | None, str | None]
    previews: dict[str, Preview] = field(default_factory=dict)

    def path(self, name, *, allow_missing=False):
        if not self.project:
            raise OperationError("missing_project", "cover", "文字计划没有工程", "带 project 重新查计划")
        return _path(self.project, name, allow_missing=allow_missing)

    def slot(self, slot_id):
        for slot in self.page.slots:
            if slot.id == slot_id:
                return slot
        raise OperationError("invalid_slot", "cover", "位置不属于本次计划", "核对 plan_id 和 slots")

    def remember(self, preview):
        # 会话内不重复编号。即使两次委托都从 S1 开始，也不能串选预览。
        key = f"V{next(_serial)}"
        self.previews[key] = preview
        return key


_plans: dict[str, Plan] = {}
_serial = count(1)


def find_plan(plan_id):
    if plan_id not in _plans:
        raise OperationError("expired_plan", "cover", "计划不在当前会话", "重新查计划，用原图重新预览")
    return _plans[plan_id]


def _path(project, name, *, allow_missing=False):
    if not name.strip() or PureWindowsPath(name).anchor:
        raise OperationError("invalid_path", "cover", "请用工程内相对路径", "核对本片工程和原图")
    return project_path(f"{project}/{name}", allow_missing=allow_missing)


def _read(path, model):
    try:
        return model.model_validate(read_record(path))
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            error = exc.errors(include_input=False)[0]
            detail = f"{error['loc']} {error['msg']}"
        else:
            detail = str(exc)
        raise OperationError("invalid_record", "cover", f"{path.name} 无效，{detail}",
                             "核对文件结构、平台键和重复字段，原件未覆盖") from exc


def _check_unique(values, name):
    if len(values) != len(set(values)):
        raise OperationError("duplicate_selection", "cover", f"{name} 重复", "每项只选一次")


def _validate(project, manifest):
    versions = {v.id: v for v in manifest.platforms}
    _check_unique([v.id for v in manifest.platforms], "平台编号")
    _check_unique([v.key for v in manifest.platforms], "平台形式")
    _check_unique([(c.owner, c.slot) for c in manifest.covers], "展示位置")
    for version in versions.values():
        if not version.title.strip() or (version.format == "shorts" and version.platform != "youtube"):
            raise OperationError("invalid_record", "cover", "标题或视频形式无效", f"核对 {MANIFEST}")
    for cover in manifest.covers:
        version = versions.get(cover.owner)
        if not version or not any(
            _positions(version.key, orientation).get(cover.slot) == cover.ratio
            for orientation in ("landscape", "portrait")
        ):
            raise OperationError("invalid_record", "cover", "平台、位置或比例不匹配", f"核对 {MANIFEST}")
        _path(project, cover.file, allow_missing=True)


def _digest(path):
    return fingerprint(path) if path.exists() else None


def _receipt(project, digest):
    return _path(project, f".videogen/platform-covers/{digest}.json", allow_missing=True)


def _manifest_digest(path):
    # JSON 文件的换行在 Windows 上可能为 CRLF。只统一排版换行，标题里的转义字符原样保留。
    if path.exists():
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    return None


def _revision(project, manifest_path):
    digest = _manifest_digest(manifest_path)
    return digest, _digest(_receipt(project, digest)) if digest else None


def _load(project):
    manifest = Manifest(platforms=[], covers=[])
    evidence = Evidence(settings=Settings(), orientation=None, pictures={})
    revision = (None, None)
    if project:
        path = _path(project, MANIFEST, allow_missing=True)
        revision = _revision(project, path)
        if revision[0]:
            manifest = _read(path, Manifest)
            _validate(project, manifest)
            if revision[1]:
                evidence = _read(_receipt(project, revision[0]), Evidence)
            else:
                # 手工编辑过的清单只当作线索，不能把新文件当成已审版本。
                evidence.settings.platforms = [v.key for v in manifest.platforms]
            if revision != _revision(project, path):
                raise _stale()
    return manifest, evidence, revision


def _inspect(plan, manifest, evidence):
    """回读已登记项。缺件、变版、未核实的手工稿保留原路径并标出来。"""
    titles = {v.id: v.title for v in manifest.platforms}
    covers = {(c.owner, c.slot): c for c in manifest.covers}
    existing = []
    missing = [m for m in plan.page.missing if m == "xhs:orientation"]
    for s in plan.page.slots:
        cover = covers.get((s.owner, s.slot))
        if not cover:
            missing.append(s.id)
            continue
        pic = evidence.pictures.get(f"{s.owner}/{s.slot}")
        issues = []
        if cover.ratio != s.ratio:
            issues.append("ratio_changed")
        if not pic:
            issues.append("unverified")
        path = plan.path(cover.file, allow_missing=True)
        if not path.exists():
            issues.append("missing_file")
        elif pic and _digest(path) != pic.sha256:
            issues.append("file_changed")
        row = Existing(slot=s.id, file=cover.file, title=titles[s.owner], issues=issues)
        if issues:
            missing.append(s.id)
        else:
            row.width, row.height = pic.width, pic.height
        existing.append(row)
    return existing, missing


def _defaults():
    local = Path(DEFAULTS)
    if is_redirect(local):
        raise OperationError("invalid_path", "cover", f"{DEFAULTS} 不能是跳转文件", "请使用数据根内的文件")
    defaults = _read(local, Settings) if local.exists() else Settings()
    _check_unique(defaults.platforms, "常用平台")
    return defaults


def _new_plan(project, platforms, orientation):
    if project is not None:
        project = project_path(project, directory=True).relative_to(Path.cwd()).as_posix()
    manifest, evidence, revision = _load(project)
    previous = evidence.settings
    # 旧片按原计划续做。新的本机设置即使有错，也不应挡住旧片返修或单做通用稿。
    if platforms is None and previous.platforms:
        platforms = previous.platforms
    defaults = _defaults() if platforms is None or set(platforms) - set(previous.platforms) else Settings()
    if platforms is None:
        platforms = defaults.platforms
    _check_unique(platforms, "本次平台")
    orientation = orientation or evidence.orientation
    versions = {v.key: v.id for v in manifest.platforms}
    # 先补上部分交付时尚未落入定稿清单的编号。只先交 P2，续做时仍能取到 P1。
    available = (f"P{i}" for i in count(1) if f"P{i}" not in versions.values())
    for key in [*previous.platforms, *platforms]:
        if key not in versions:
            versions[key] = next(available)
    page = PlanPage(plan_id=uuid4().hex, platforms=[], slots=[], existing=[], missing=[])
    for key in platforms:
        if key not in previous.platforms:
            previous.platforms.append(key)
            previous.preferences[key] = defaults.preferences.get(key, "")
        short = key == "youtube_shorts"
        owner = versions[key]
        page.platforms.append(Requirement(
            id=owner, platform="youtube" if short else key, format="shorts" if short else "video",
            preference=previous.preferences.get(key, ""),
        ))
        positions = _positions(key, orientation)
        if not positions:
            page.missing.append("xhs:orientation")
        for name, ratio in positions.items():
            page.slots.append(Slot(id=f"S{len(page.slots) + 1}", owner=owner, slot=name, ratio=ratio))
    if "xhs" in platforms or "xhs" not in previous.platforms:
        evidence.orientation = orientation
    plan = Plan(project, page, manifest, evidence, revision)
    if revision[0]:
        page.existing, page.missing = _inspect(plan, manifest, evidence)
    _plans[page.plan_id] = plan
    return plan


def get_cover_plan(
    project: str | None = None,
    platforms: list[Target] | None = None,
    orientation: Orientation | None = None,
    plan_id: str | None = None,
    offset: int = 0,
) -> PlanResult:
    """查本片平台、偏好、展示位置、已有图和缺项。project 如 projects/片名，只拟文案可省。
    platforms 本次指定优先，省略沿用本片或发布平台.json，空列表只做通用稿。youtube 为普通视频，youtube_shorts 为 Shorts。
    小红书按正片显示方向传 orientation。S 编号仅属本次 plan_id。超大结果按 plan_id 和 next_offset 续接 json_part 全文。
    """
    if plan_id is not None:
        if any(x is not None for x in [project, platforms, orientation]):
            raise ValueError("续读只传 plan_id 和 offset")
        page = find_plan(plan_id).page
    else:
        if offset:
            raise ValueError("续读时请传 plan_id")
        page = _new_plan(project, platforms, orientation).page
    if not offset and fits(page):
        return PlanResult(page)
    text = page.model_dump_json()
    if not 0 <= offset < len(text):
        raise ValueError("请按 next_offset 续读本批计划")
    part = PlanPart(plan_id=page.plan_id, offset=offset, next_offset=None, json_part=text[offset:])
    while not fits(part):
        part.json_part = part.json_part[:len(part.json_part) // 2]
        part.next_offset = offset + len(part.json_part)
    return PlanResult(part)


def _stale():
    return OperationError("stale_plan", "cover", "本片平台清单或核验记录已变",
                          "保留新编辑，重新查计划并用原图预览需要变更的项")


def _selection(plan, selected):
    if not selected or any(key not in plan.previews for key in selected):
        raise OperationError("invalid_selection", "cover", "缺少本批有效的预览编号", "核对 plan_id 和 selected")
    picks = [plan.previews[key] for key in selected]
    _check_unique([p.slot.id for p in picks], "展示位置")
    replaced = {(p.slot.owner, p.slot.slot) for p in picks}
    titles = {}
    for pick in picks:
        if titles.setdefault(pick.slot.owner, pick.title) != pick.title:
            raise OperationError("title_conflict", "cover", "同一平台形式选中了不同标题", "统一后重新预览")
    for version in plan.manifest.platforms:
        if version.id in titles and titles[version.id] != version.title:
            keep = [c.slot for c in plan.manifest.covers
                    if c.owner == version.id and (c.owner, c.slot) not in replaced]
            if keep:
                raise OperationError("title_conflict", "cover", "改标题还需核对该平台其余已存图片",
                                     "沿用原标题，或把其余原图配新标题重新预览后一起选中", slots=keep)
    return picks


def _save(plan, path, picks):
    if _revision(plan.project, path) != plan.revision:
        raise _stale()
    versions = {v.id: v for v in plan.manifest.platforms}
    covers = {(c.owner, c.slot): c for c in plan.manifest.covers}
    evidence = plan.evidence.model_copy(deep=True)
    owners = {v.id: v for v in plan.page.platforms}
    for pick in picks:
        s = pick.slot
        v = owners[s.owner]
        versions[s.owner] = Title(id=v.id, platform=v.platform, format=v.format, title=pick.title)
        covers[s.owner, s.slot] = Cover(owner=s.owner, slot=s.slot, ratio=s.ratio, file=pick.file)
        evidence.pictures[f"{s.owner}/{s.slot}"] = pick.picture
    manifest = Manifest(platforms=list(versions.values()), covers=list(covers.values()))
    _, missing = _inspect(plan, manifest, evidence)
    changed = [p.slot.id for p in picks if p.slot.id in missing]
    if changed:
        raise OperationError("file_changed", "cover", "选图已变或缺失",
                             "只重看变动项，其余预览仍可选", slots=changed)
    data = manifest.model_dump()
    # 与 write_record 的编码一致。先写该版回执，再原子切换清单，旧清单仍可按摘要回读。
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, indent=2).encode()).hexdigest()
    receipt = _receipt(plan.project, digest)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    if _revision(plan.project, path) != plan.revision:
        raise _stale()
    if not receipt.exists() or _read(receipt, Evidence) != evidence:
        write_record(receipt, evidence.model_dump())
    if plan.revision[0] != digest:
        if _manifest_digest(path) != plan.revision[0]:
            raise _stale()
        write_record(path, data, create=not plan.revision[0])
    plan.manifest, plan.evidence = manifest, evidence
    plan.revision = _revision(plan.project, path)
    return SaveResult(status="partial" if missing else "saved", file=path.relative_to(Path.cwd()).as_posix(),
                      saved=[p.slot.id for p in picks], missing=missing)


def save_platform_covers(plan_id: str, selected: list[str]) -> SaveResult:
    """仅保存本批明确选中的预览编号，如 ["V1","V2"]。同平台同形式用同一标题，改标题须复看该版本已存的各图。
    只写工程内的平台标题封面.json 和本地核验记录。missing 为本计划尚缺的位置。不改视频或公共稿，不上传。
    """
    plan = find_plan(plan_id)
    picks = _selection(plan, selected)
    path = plan.path(MANIFEST, allow_missing=True)
    try:
        with record_lock(path):
            return _save(plan, path, picks)
    except OSError as exc:
        raise OperationError("save_failed", "cover", str(exc), "核对本片目录与写入权限后按原编号重试") from exc
