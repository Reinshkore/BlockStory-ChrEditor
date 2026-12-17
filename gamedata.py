"""从本机游戏文件派生物品、生物与任务目录。

只读取用户已经安装的 Block Story；缓存中仅保留 ID、译名和任务结构摘要，
不导出贴图、音频、任务正文等原始资产。游戏更新后按文件大小/mtime 自动重建。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT / ".cache"
# v9：14.6 SkyWhisp 任务组、biomestep / biome_steps、5 个生物枚举；旧缓存必须重建。
CACHE_FILE = CACHE_DIR / "game_catalog_v9.json"
SOURCE_FILES = ("resources.assets", "sharedassets0.assets", "sharedassets2.assets", "level2")

#: 这些步骤类型在运行时会被拆成两个步骤：`<id>` 与收尾的 `<id>~end`
#: （QuestStepFinish.CreateFinishStep）。存档里两个 id 都会出现。
FINISH_STEP_TAGS = frozenset({"killstep", "collectstep", "consumestep",
                              "craftstep", "removestep", "biomestep"})

# 游戏目录来源，优先级：BS_GAME_DATA_DIR 环境变量 > Steam 库自动探测。
GAME_DATA_ENV = "BS_GAME_DATA_DIR"
_STEAM_ROOTS: tuple[Path, ...] = tuple(
    Path(f"{drive}/{folder}")
    for drive in ("C:", "D:", "E:", "F:", "G:")
    for folder in ("Program Files (x86)/Steam", "Program Files/Steam",
                   "Steam", "SteamLibrary", "Games/Steam")
) + (
    Path.home() / ".steam" / "steam",
    Path.home() / ".local" / "share" / "Steam",
    Path("/Applications/Steam.app/Contents/Resources"),
)

# Blocksters.Terrain.chunk.MOBTypes : byte，顺序就是存档 data 数值。
MOB_TYPES: tuple[str, ...] = (
    "BabyHorseOld", "HorseOld", "SmallWorm", "MediumWorm", "BigWorm", "Striker",
    "SkeletonNormal", "SkeletonFresh", "SkeletonDark", "SkeletonMage", "SmallHugo",
    "BigHugo", "BabyGoblin", "MrGoblin", "DarkBoss", "Spider", "GiantSpider",
    "SnowWorm", "SnowBigWorm", "DarkWorm", "DarkBigWorm", "Lizard", "DuckF",
    "DuckM", "Shark", "Megalodon", "Bird", "Werewoolf", "WerewoolfBlack",
    "Jackelope", "FeralPig", "TriggerFish", "GruntFish", "ClownFish", "Dolphin",
    "LionFish", "Otter", "Squid", "Starfish", "Stingray", "Turtle", "Urchin",
    "Yeti", "Viking", "Barlog", "TRex", "Hydra", "Snake", "Dragon", "DragonBug",
    "DragonBat", "Basilisk", "Squirrel", "Eagle", "Chupacabra", "BobCat", "Pig",
    "WhiteSheep", "BlackSheep", "ColoredSheep", "IceElemental", "SourceOfLife",
    "ShadowHunter", "Warrior", "FemaleWarrior", "IceDragon", "Cow", "Bull",
    "Tiger", "Panther", "Raven", "WhiteRaven", "BearGrizzly", "BearPolar", "Bear",
    "BabyBearGrizzly", "BabyBearPolar", "BabyBear", "Chicken", "Rooster", "Deer",
    "BabyDeer", "MissDeer", "JungleBat", "SwampSnake", "GoblinWarrior",
    "ForgottenGoblin", "Ashkore", "Visitors", "Tentaclon", "PoisonDartFrog", "Shiva",
    "Wizard", "DragonLord", "Mati", "VikingShip", "AlchemistShip", "Jellyfish",
    "Manowar", "DumboOctopus", "Dunkleosteus", "Fangtooth", "Gulper", "Purplefish",
    "Tylosaurus", "Liopleurodon", "Dagi", "SwampGolem", "Phoenix", "Rucal", "Mech",
    "Bulm", "Umhi", "Dreamcat", "Screl", "Fuza", "PeasantMale", "PeasantFemale",
    "SpaceWren", "Frog", "Stormbringer", "Umbrosk", "Glaciros", "EmberTyr",
    "Seraphax", "Zerath", "Rat", "Wyvern", "OrbisFelix", "CrescentRay",
    "InfelixCentrum", "DragonWorm", "Manticore", "Orthros", "Raptor", "Triceratops",
    "LavaGolem", "SnowGolem", "MountainGolem", "FemaleKnight", "Horse", "BabyHorse",
    "CaveScorpion", "THEDRAGON", "UndeadDragon", "Wyrm", "FantasyTiger",
    "DragonTurtle", "AbyssDragon", "Scorpion", "Unicorn", "MushroomMonster",
    "Elongata", "WildSpirit", "Mantarion", "Pegasus", "Sunfish", "Ammonite",
    "LeopardSeal", "Orca", "Marlin", "Beluga", "Amberjack", "DreamWhisp",
    # 14.6 追加（顺序即存档 byte 值；DontSpawn 是枚举哨兵，也必须保留位置）
    "Butterfly", "SkyWhisp", "Undead", "IronsideBeetle", "DontSpawn",
)

SPAWNER_ITEMS = {
    "Animal Spawner", "Antique Spawner", "Monster Spawner", "Nest", "Spider Web",
    "Desert Bird Spawner", "Alien Spawner", "Bug Spawner", "Duck Spawner",
    "Realm Spawner", "Sand Spawner", "Swamp Spawner", "Spawner Green Coral",
}


@dataclass(frozen=True)
class Entry:
    id: str
    en: str
    zh: str
    category: str = ""
    spawner: bool = False
    id16: int = 0
    ru: str = ""
    pt: str = ""
    es: str = ""

    def name(self, lang: str) -> str:
        translated = {"zh": self.zh, "ru": self.ru, "pt": self.pt, "es": self.es}.get(lang, "")
        return translated or self.en or self.id

    def label(self, lang: str) -> str:
        name = self.name(lang)
        return name if name == self.id else f"{name} — {self.id}"


@dataclass(frozen=True)
class QuestTarget:
    step: str
    kind: str
    target: str
    count: int
    key: str


@dataclass(frozen=True)
class QuestGate:
    """主线步骤上的门控：在 ``step`` 步骤要前进时，需要 ``quest`` 处于 ``step_required``。

    来自 ``<option>`` 里的 ``<complete quest="…" step="…"/>``。程序按 ``step`` 字段的排序
    只用于估算先后（XML 中的步骤声明顺序），所以只记录判定需要的三元组。
    """

    step: str
    quest: str
    step_required: str = "#end"


@dataclass(frozen=True)
class QuestDef:
    title: str
    npc: str
    daily: bool
    en: str = ""
    zh: str = ""
    daily_tiers: tuple[int, ...] = ()
    deps: tuple[str, ...] = ()
    #: 与 deps 一一对应的所需步骤（缺省为 "#end"）；来自根 <complete step="…"/>。
    dep_steps: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    #: 会额外生成 `<id>~end` 收尾步骤的动作型步骤 id
    finish_steps: tuple[str, ...] = ()
    #: XML 标签为 `<biomestep>` 的步骤：目标来自世界群系数据，不是存档计数
    biome_steps: tuple[str, ...] = ()
    #: 步骤里的门控条件：某些步骤要离开，需要别的任务处于指定步骤
    gates: tuple[QuestGate, ...] = ()
    #: 无法到达 #end / #end_dark_side、只能循环重来的任务（重赛挑战）
    repeatable: bool = False
    #: 可重复任务停在“可对话再次触发”的步骤（如 #start 或 defeat）
    repeat_step: str = ""
    targets: tuple[QuestTarget, ...] = ()
    recipes: tuple[str, ...] = ()
    source_order: int = 0
    ru: str = ""
    pt: str = ""
    es: str = ""
    #: "current" 或 "old"；旧任务线由 Resources/Quests/Old 加载，键名多一个 "Old " 前缀。
    line: str = "current"
    #: <store> 商店任务：以 #close 结束、不写存档，编辑器按只读处理。
    shop: bool = False


@dataclass
class Catalog:
    items: dict[str, Entry] = field(default_factory=dict)
    mobs: dict[str, Entry] = field(default_factory=dict)
    quests: dict[str, QuestDef] = field(default_factory=dict)
    #: 旧任务线任务（resources.assets 的 Quests/Old + 商店任务），与当前线同名不同源。
    old_quests: dict[str, QuestDef] = field(default_factory=dict)
    #: 14.6 Skyblock 专属 Sky Whisp 任务（resources.assets 的 Quests/SkyWhisp）。
    #: 存档键与当前线同为无前缀的 `Quest:`，但不属于主线和旧线。
    skyblock_quests: dict[str, QuestDef] = field(default_factory=dict)
    #: 当前与旧任务线的配方奖励全集：title -> recipe names。
    quest_recipes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    source: str = ""
    error: str = ""
    version: str = ""

    def for_line(self, line: str) -> dict[str, QuestDef]:
        return self.old_quests if line == "old" else self.quests

    def quest_for_title(self, title: str, line: str = "current") -> QuestDef | None:
        """按键前缀找任务定义：当前线含 Skyblock 的 Sky Whisp 任务。"""
        if line == "old":
            return self.old_quests.get(title)
        return self.quests.get(title) or self.skyblock_quests.get(title)

    def is_spawner(self, item_id: str) -> bool:
        entry = self.items.get(item_id)
        return entry.spawner if entry else item_id in SPAWNER_ITEMS

    def item_label(self, item_id: str, lang: str, data: int = 0) -> str:
        entry = self.items.get(item_id)
        if entry is None:
            # 目录外物品（模组运行时注册、或已从游戏移除的内容）：加星号标记。
            return f"*{item_id}"
        if self.is_spawner(item_id) and data in range(len(MOB_TYPES)):
            mob_id = MOB_TYPES[data]
            mob = self.mobs.get(mob_id)
            mob_name = (mob.name(lang) if mob else mob_id) or mob_id
            template = (entry.name(lang) if entry else item_id) or item_id
            try:
                base = template.format(mob_name)
            except (ValueError, IndexError):
                base = f"{mob_name} {template}"
            return f"{base} — {item_id} · data {data}"
        return entry.label(lang) if entry else item_id

    def search_items(self, query: str, lang: str) -> list[Entry]:
        return _search(self.items.values(), query, lang)

    def search_mobs(self, query: str, lang: str) -> list[tuple[int, Entry]]:
        rows = [(i, self.mobs.get(name, Entry(name, name, name)))
                for i, name in enumerate(MOB_TYPES)]
        needle = query.strip().casefold()
        return [(i, e) for i, e in rows
                if needle in str(i) or any(needle in value.casefold() for value in
                                           (e.id, e.en, e.zh, e.ru, e.pt, e.es))]


def _search(entries: Iterable[Entry], query: str, lang: str) -> list[Entry]:
    needle = query.strip().casefold()
    rows = list(entries)
    if needle:
        rows = [e for e in rows if any(needle in value.casefold() for value in
                                       (e.id, e.en, e.zh, e.ru, e.pt, e.es))]
    return sorted(rows, key=lambda e: e.name(lang).casefold())


def _steam_roots() -> list[Path]:
    """常见 Steam 安装位置，外加 libraryfolders.vdf 里登记的其它游戏库。"""
    roots: list[Path] = list(_STEAM_ROOTS)
    for base in _STEAM_ROOTS:
        for cfg in (base / "steamapps" / "libraryfolders.vdf",
                    base / "config" / "libraryfolders.vdf"):
            try:
                text = cfg.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for raw in re.findall(r'"path"\s+"([^"]+)"', text):
                roots.append(Path(raw.replace("\\\\", "\\")))
    return roots


def game_data_dir() -> Path:
    """定位 Block Story 的 `*_Data` 目录。

    先看 BS_GAME_DATA_DIR；未设置时扫描常见 Steam 库。找不到就返回一个
    约定路径，让上层把实际查找位置显示在错误提示里。
    """
    override = os.environ.get(GAME_DATA_ENV, "").strip().strip('"')
    if override:
        return Path(override)
    for root in _steam_roots():
        candidate = root / "steamapps" / "common" / "BlockStory" / "Block Story_Data"
        if (candidate / "level2").is_file():
            return candidate
    return (_STEAM_ROOTS[0] / "steamapps" / "common" / "BlockStory"
            / "Block Story_Data")


def _fingerprint(source: Path) -> dict[str, Any]:
    """按内容而非 mtime 判断游戏更新：Steam 的批量旧时间戳不能作为版本依据。"""
    out = []
    for name in (*SOURCE_FILES, "Managed/Assembly-CSharp.dll"):
        p = source / name
        if not p.is_file():
            continue
        digest = hashlib.sha256()
        with p.open("rb") as stream:
            for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                digest.update(block)
        out.append({"name": name, "size": p.stat().st_size, "sha256": digest.hexdigest()})
    extractor = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return {"parser": 9, "extractor": extractor, "files": out}


def load_catalog(refresh: bool = False) -> Catalog:
    """优先读派生缓存；只有游戏文件变化或用户刷新时才扫描 Unity 资源。"""
    source = game_data_dir()
    fingerprint = _fingerprint(source)
    if not refresh and CACHE_FILE.is_file():
        try:
            payload = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if payload.get("fingerprint") == fingerprint and fingerprint:
                return _from_payload(payload)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    try:
        catalog = _extract(source)
    except Exception as exc:  # 资源损坏/未安装时编辑器其余功能仍可用
        return Catalog(error=f"{type(exc).__name__}: {exc}", source=str(source))
    payload = _to_payload(catalog)
    payload["fingerprint"] = fingerprint
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        os.replace(tmp, CACHE_FILE)
    except OSError:
        pass
    return catalog


def _to_payload(c: Catalog) -> dict[str, Any]:
    return {
        "source": c.source,
        "version": c.version,
        "items": {k: asdict(v) for k, v in c.items.items()},
        "mobs": {k: asdict(v) for k, v in c.mobs.items()},
        "quests": {k: {**asdict(v), "deps": list(v.deps),
                       "dep_steps": list(v.dep_steps),
                       "steps": list(v.steps), "finish_steps": list(v.finish_steps),
                       "gates": [asdict(g) for g in v.gates],
                       "daily_tiers": list(v.daily_tiers), "recipes": list(v.recipes),
                       "targets": [asdict(x) for x in v.targets]}
                   for k, v in c.quests.items()},
        "old_quests": {k: {**asdict(v), "deps": list(v.deps),
                           "dep_steps": list(v.dep_steps),
                           "steps": list(v.steps), "finish_steps": list(v.finish_steps),
                           "gates": [asdict(g) for g in v.gates],
                           "daily_tiers": list(v.daily_tiers), "recipes": list(v.recipes),
                           "targets": [asdict(x) for x in v.targets]}
                       for k, v in c.old_quests.items()},
        "skyblock_quests": {k: {**asdict(v), "deps": list(v.deps),
                                "dep_steps": list(v.dep_steps),
                                "steps": list(v.steps), "finish_steps": list(v.finish_steps),
                                "gates": [asdict(g) for g in v.gates],
                                "daily_tiers": list(v.daily_tiers), "recipes": list(v.recipes),
                                "targets": [asdict(x) for x in v.targets]}
                            for k, v in c.skyblock_quests.items()},
        "quest_recipes": {k: list(v) for k, v in c.quest_recipes.items()},
    }


def _quest_from_payload(v: dict[str, Any]) -> QuestDef:
    return QuestDef(title=v["title"], npc=v["npc"], daily=v["daily"],
                    en=v.get("en", ""), zh=v.get("zh", ""),
                    daily_tiers=tuple(v.get("daily_tiers", ())),
                    deps=tuple(v.get("deps", ())),
                    dep_steps=tuple(v.get("dep_steps", ())),
                    steps=tuple(v.get("steps", ())),
                    finish_steps=tuple(v.get("finish_steps", ())),
                    biome_steps=tuple(v.get("biome_steps", ())),
                    gates=tuple(QuestGate(**g) for g in v.get("gates", ())),
                    repeatable=v.get("repeatable", False),
                    repeat_step=v.get("repeat_step", ""),
                    targets=tuple(QuestTarget(**x) for x in v.get("targets", ())),
                    recipes=tuple(v.get("recipes", ())),
                    source_order=v.get("source_order", 0),
                    ru=v.get("ru", ""), pt=v.get("pt", ""), es=v.get("es", ""),
                    line=v.get("line", "current"), shop=v.get("shop", False))


def _from_payload(p: dict[str, Any]) -> Catalog:
    return Catalog(
        items={k: Entry(**v) for k, v in p.get("items", {}).items()},
        mobs={k: Entry(**v) for k, v in p.get("mobs", {}).items()},
        quests={k: _quest_from_payload(v) for k, v in p.get("quests", {}).items()},
        old_quests={k: _quest_from_payload(v) for k, v in p.get("old_quests", {}).items()},
        skyblock_quests={k: _quest_from_payload(v) for k, v in p.get("skyblock_quests", {}).items()},
        quest_recipes={k: tuple(v) for k, v in p.get("quest_recipes", {}).items()},
        source=p.get("source", ""), version=p.get("version", ""),
    )


def parse_po(text: str) -> dict[str, str]:
    """解析游戏使用的简化 PO（msgid/msgstr + 连续字符串行）。"""
    out: dict[str, str] = {}
    key: str | None = None
    value: str | None = None
    part = ""

    def quoted(raw: str) -> str:
        try:
            return json.loads(raw)
        except ValueError:
            return raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            if key is not None and value is not None:
                out[key] = value
            key, value, part = quoted(line[6:].strip()), None, "key"
        elif line.startswith("msgstr "):
            value, part = quoted(line[7:].strip()), "value"
        elif line.startswith('"'):
            if part == "key" and key is not None:
                key += quoted(line)
            elif part == "value" and value is not None:
                value += quoted(line)
    if key is not None and value is not None:
        out[key] = value
    return out


def _text(asset: Any) -> str:
    raw = asset.m_Script
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogateescape")
    return raw.decode("utf-8-sig", "replace")


def _language(table: dict[str, str]) -> str:
    header = table.get("", "")
    match = re.search(r"^Language:\s*([^\n]+)", header, re.MULTILINE)
    return match.group(1).strip() if match else ""


def _extract(source: Path) -> Catalog:
    import UnityPy  # 延迟导入：无游戏文件时不影响其他模块

    if not (source / SOURCE_FILES[0]).is_file():
        raise FileNotFoundError(source / SOURCE_FILES[0])
    translations: dict[str, dict[str, dict[str, str]]] = {}
    quests: dict[str, QuestDef] = {}
    old_quests: dict[str, QuestDef] = {}
    skyblock_quests: dict[str, QuestDef] = {}
    quest_recipes: dict[str, tuple[str, ...]] = {}
    version = ""
    order = 0
    old_order = 0
    sky_order = 0
    for filename in SOURCE_FILES:
        path = source / filename
        if not path.is_file():
            continue
        env = UnityPy.load(str(path))
        for obj in env.objects:
            if obj.type.name != "TextAsset":
                continue
            asset = obj.read()
            text = _text(asset)
            stripped = text.lstrip()
            if asset.m_Name == "Version":
                version = stripped
            if "msgid" in text[:500] and "msgstr" in text[:500]:
                table = parse_po(text)
                lang = _language(table)
                if lang in {"en", "zh_CN", "ru", "pt_BR", "es"}:
                    target = translations.setdefault(asset.m_Name, {}).setdefault(lang, {})
                    for key, value in table.items():
                        if key and value:
                            target[key] = value
            elif stripped.startswith("<quest"):
                # resources.assets 是 Resources/Quests/Old：旧任务线；sharedassets2 是内置当前线。
                line = "old" if filename == "resources.assets" else "current"
                quest = _parse_quest(stripped, old_order if line == "old" else order, line)
                if quest is None:
                    continue
                is_sky = line == "old" and quest.npc == "SkyWhisp"
                if is_sky:
                    # 14.6 的 Sky Whisp 任务也在 resources.assets，但键前缀与当前线相同，
                    # 且只在 Skyblock 世界加载；从旧任务线拆出，避免污染旧线 37 个任务。
                    quest = _parse_quest(stripped, sky_order, "current")
                    if quest is None:
                        continue
                if "<store" in stripped:
                    quest = replace(quest, shop=True)
                if quest.recipes:
                    quest_recipes[quest.title] = tuple(dict.fromkeys(
                        quest_recipes.get(quest.title, ()) + quest.recipes))
                if is_sky:
                    skyblock_quests[quest.title] = quest
                    sky_order += 1
                elif line == "old":
                    old_quests[quest.title] = quest
                    old_order += 1
                else:
                    quests[quest.title] = quest
                    order += 1
                    if quest.shop:
                        # 游戏的 AddShopQuests 把 <store> 任务也以 "Old " 前缀加载到旧线。
                        old_quests[quest.title] = replace(
                            quest, line="old", source_order=old_order)
                        old_order += 1
    for group in (quests, old_quests, skyblock_quests):
        for title, quest in list(group.items()):
            sheet = translations.get(quest.npc, {})
            group[title] = QuestDef(
                title=quest.title, npc=quest.npc, daily=quest.daily,
                en=sheet.get("en", {}).get(title, title),
                zh=sheet.get("zh_CN", {}).get(title, ""),
                ru=sheet.get("ru", {}).get(title, ""),
                pt=sheet.get("pt_BR", {}).get(title, ""),
                es=sheet.get("es", {}).get(title, ""),
                daily_tiers=quest.daily_tiers, deps=quest.deps,
                dep_steps=quest.dep_steps, steps=quest.steps,
                finish_steps=quest.finish_steps, biome_steps=quest.biome_steps,
                gates=quest.gates,
                repeatable=quest.repeatable, repeat_step=quest.repeat_step,
                targets=quest.targets, recipes=quest.recipes,
                source_order=quest.source_order, line=quest.line, shop=quest.shop)
    item_defs = _extract_item_db(source)
    items: dict[str, Entry] = {}
    for item_id, definition in item_defs.items():
        names = translations.get("ItemNames", {})
        items[item_id] = Entry(
            item_id, names.get("en", {}).get(item_id, item_id),
            names.get("zh_CN", {}).get(item_id, ""),
            category=definition["category"], spawner=definition["spawner"],
            id16=definition["id16"], ru=names.get("ru", {}).get(item_id, ""),
            pt=names.get("pt_BR", {}).get(item_id, ""),
            es=names.get("es", {}).get(item_id, ""))
    mobs: dict[str, Entry] = {}
    for mob_id in MOB_TYPES:
        mob_sheets, item_sheets = translations.get("Mobs", {}), translations.get("ItemNames", {})
        def localized(code: str) -> str:
            return mob_sheets.get(code, {}).get(mob_id) or item_sheets.get(code, {}).get(mob_id) or ""
        mobs[mob_id] = Entry(mob_id, localized("en") or mob_id, localized("zh_CN"),
                             ru=localized("ru"), pt=localized("pt_BR"), es=localized("es"))
    return Catalog(items=items, mobs=mobs, quests=quests, old_quests=old_quests,
                   skyblock_quests=skyblock_quests, quest_recipes=quest_recipes,
                   source=str(source), version=version)


def _extract_item_db(source: Path) -> dict[str, dict[str, Any]]:
    """读取 level2 里的 InvDatabase，而不是把翻译键误当作可加载物品。"""
    import UnityPy
    from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator

    env = UnityPy.load(str(source / "level2"))
    unity_version = env.assets[0].unity_version
    generator = TypeTreeGenerator(unity_version)
    generator.load_local_dll_folder(str(source / "Managed"))
    nodes = generator.get_nodes_up("Assembly-CSharp.dll", "InvDatabase")
    categories = ("Blocks", "Items", "Weapons", "Tools", "Armor", "Animals",
                  "Plants", "Vehicles", "Hide", "Foods")
    out: dict[str, dict[str, Any]] = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            behaviour = obj.read(check_read=False)
            if behaviour.m_Script.read().m_ClassName != "InvDatabase":
                continue
            tree = obj.read_typetree(nodes)
        except (ValueError, AttributeError):
            continue
        for item in tree.get("items", []):
            name = item.get("name", "")
            if not name:
                continue
            category = item.get("category", 0)
            out[name] = {
                "id16": int(item.get("id16", 0)),
                "spawner": bool(int(item.get("options", 0)) & 0x10),
                "category": categories[category] if 0 <= category < len(categories) else str(category),
            }
    if not out:
        raise ValueError("No InvDatabase items found in level2")
    return out


def _option_actions(step: ET.Element):
    """步骤的直接动作 + option 内的动作；info/desc 等展示节点不递归。"""
    for child in step:
        if child.tag == "option":
            yield from _option_actions(child)
        elif child.tag in {"kill", "consume"}:
            yield child


def _parse_quest(text: str, order: int, line: str = "current") -> QuestDef | None:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    title = root.attrib.get("title", "").strip()
    if not title:
        return None
    prefix = "Old " if line == "old" else ""
    steps = tuple(child.attrib.get("id", "") for child in root
                  if child.tag.endswith("step") and child.attrib.get("id"))
    finish_steps = tuple(child.attrib.get("id", "") for child in root
                         if child.tag in FINISH_STEP_TAGS and child.attrib.get("id"))
    biome_steps = tuple(child.attrib.get("id", "") for child in root
                        if child.tag == "biomestep" and child.attrib.get("id"))
    targets: list[QuestTarget] = []
    for step in root:
        step_id = step.attrib.get("id")
        if not step_id:
            continue
        for child in _option_actions(step):
            target = child.attrib.get("enemy") if child.tag == "kill" else child.attrib.get("target", "Player")
            if not target:
                continue
            count = _as_int(child.attrib.get("count"), 1)
            if child.tag == "kill":
                try:
                    saved_target = str(MOB_TYPES.index(target))
                except ValueError:
                    continue
                key = f"{prefix}Quest: {title} {step_id} kill {saved_target}"
            else:
                key = f"{prefix}Quest: {title} {step_id} {target} consume {child.attrib.get('item', 'Food')}"
            targets.append(QuestTarget(step_id, child.tag, target, count, key))
    tiers: set[int] = set()
    for step in root:
        if step.attrib.get("id") != "#start":
            continue
        for option in step.findall("option"):
            for complete in option.findall("complete"):
                count = _as_int(complete.attrib.get("count"), -1)
                if count >= 0:
                    tiers.add(count)
    recipes = tuple(dict.fromkeys(
        reward.attrib["recipe"].strip() for reward in root.iter("reward")
        if reward.attrib.get("recipe", "").strip()))
    dep_pairs = [(x.attrib["quest"], x.attrib.get("step", "#end"))
                 for x in root.findall("complete") if x.attrib.get("quest")]
    gates: list[QuestGate] = []
    for step in root:
        if not step.tag.endswith("step"):
            continue
        step_id = step.attrib.get("id")
        if not step_id:
            continue
        for option in step.findall("option"):
            for complete in option.iter("complete"):
                quest = complete.attrib.get("quest")
                if quest:
                    gates.append(QuestGate(step_id, quest,
                                           complete.attrib.get("step", "#end")))
    repeatable, repeat_step = _repeatable_step(root, steps, "<store" not in text)
    return QuestDef(title=title, npc=root.attrib.get("npc", ""),
                    daily=root.find("daily") is not None,
                    daily_tiers=tuple(sorted(tiers)),
                    deps=tuple(quest for quest, _step in dep_pairs),
                    dep_steps=tuple(step for _quest, step in dep_pairs),
                    steps=steps, finish_steps=finish_steps,
                    biome_steps=biome_steps,
                    gates=tuple(dict.fromkeys(gates)),
                    repeatable=repeatable, repeat_step=repeat_step,
                    targets=tuple(targets), recipes=recipes, source_order=order,
                    line=line)


_END_STEPS = frozenset({"#end", "#end_dark_side"})


def _repeatable_step(root: ET.Element, steps: tuple[str, ...],
                     eligible: bool = True) -> tuple[bool, str]:
    """找出只能循环重来的任务，以及它“可对话再次触发”时所在的步骤。

    判定来自选项图：从 #start 出发无法到达 #end / #end_dark_side，且存在环。
    就绪步骤优先取环上的 #start（Trial of Oblivion Rematch、
    The First Dragon Rematch 打完都回到 #start）；若 #start 不在环上，
    取带 <kill> 的胜利选项所指向的环节点（Final Battle Dialog 的 defeat）。
    """
    if not eligible or not steps or "#start" not in steps:
        return False, ""
    known = set(steps) | _END_STEPS
    edges: dict[str, set[str]] = {step: set() for step in steps}
    edges.update({end: set() for end in _END_STEPS})
    kill_targets: list[str] = []
    for step in root:
        if not step.tag.endswith("step"):
            continue
        source = step.attrib.get("id")
        if source not in edges:
            continue
        for option in step.findall("option"):
            destinations = []
            for attr in ("to", "auto", "fail"):
                target = option.attrib.get(attr, "")
                if target in known:
                    edges[source].add(target)
                    destinations.append(target)
            if destinations and any(True for _ in option.iter("kill")):
                kill_targets.extend(destinations)

    def reachable(start: str) -> set[str]:
        seen: set[str] = set()
        stack = [start]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(edges.get(node, ()))
        return seen

    from_start = reachable("#start")
    if from_start & _END_STEPS:
        return False, ""
    cyclic: set[str] = set()
    for node in from_start:
        if node in _END_STEPS:
            continue
        for nxt in edges.get(node, ()):
            if node in reachable(nxt):
                cyclic.add(node)
                break
    if not cyclic:
        return False, ""
    if "#start" in cyclic:
        return True, "#start"
    for target in kill_targets:
        if target in cyclic:
            return True, target
    # 兜底：环上离 #start 最近的节点
    distance = {"#start": 0}
    queue = ["#start"]
    while queue:
        node = queue.pop(0)
        for nxt in edges.get(node, ()):
            if nxt not in distance:
                distance[nxt] = distance[node] + 1
                queue.append(nxt)
    ready = min(cyclic, key=lambda node: (distance.get(node, 10 ** 6), steps.index(node)))
    return True, ready


def _as_int(raw: Any, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default
