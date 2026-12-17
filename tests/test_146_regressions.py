"""14.6 回归：新生物枚举、Sky Whisp 任务组、biomestep 收尾步骤、Narwhal 宠物。

游戏 14.6 在 resources.assets 里新增了 33 个 Sky Whisp 任务；它们的存档键前缀与
当前线相同（`Quest:`），但只在 Skyblock（沙盒 + seed skyblock）世界加载，
不能混进旧任务线。另新增 biomestep（同样生成 `<id>~end` 收尾步骤）与 5 个生物枚举。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gamedata  # noqa: E402
import model  # noqa: E402
import questops  # noqa: E402
import schema  # noqa: E402
import validate  # noqa: E402

_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name + (f" {detail}" if detail and not cond else ""))
    if not cond:
        _failures.append(name)


def test_synthetic() -> None:
    q = gamedata._parse_quest(
        '<quest npc="SkyWhisp" title="Sample"><step id="#start">'
        '<option to="urban"/></step>'
        '<biomestep id="urban"><biome name="SpaceUrban" size="1"/>'
        '<option auto="x"/></biomestep></quest>', 0, "current")
    check("biomestep 进入步骤表", q is not None and "urban" in q.steps)
    check("biomestep 进入收尾步骤表", q is not None and "urban" in q.finish_steps)
    check("biomestep 收尾步骤被校验接受",
          q is not None and not validate.value_is_invalid_step("urban~end", q))
    check("biomestep 原始步骤仍有效",
          q is not None and not validate.value_is_invalid_step("urban", q))
    check("biomestep 记录到 biome_steps 元数据",
          q is not None and q.biome_steps == ("urban",), str(q.biome_steps if q else None))

    check("14.6 生物枚举追加在末尾", gamedata.MOB_TYPES[-5:] == (
        "Butterfly", "SkyWhisp", "Undead", "IronsideBeetle", "DontSpawn"),
        str(gamedata.MOB_TYPES[-5:]))
    check("旧生物索引不变", gamedata.MOB_TYPES[163] == "DreamWhisp"
          and len(gamedata.MOB_TYPES) == 169, str(len(gamedata.MOB_TYPES)))

    pets = schema.detect_pets({"NarwhalUnlocked", "Narwhal_Name", "Narwhal(Clone) Current Level"})
    check("识别新宠物 Narwhal", pets == {"Narwhal"}, str(pets))
    spec = schema.spec_for("NarwhalUnlocked", pets)
    check("Narwhal 解锁键按槽位数", spec is not None and spec.kind == "int"
          and spec.cat == "pet_meta" and spec.vmax == 16)
    check("Narwhal 在已知宠物表", "Narwhal" in schema.KNOWN_PETS)


def test_real_catalog() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过真实目录检查")
        return
    check("版本读取 14.6", catalog.version == "14.6", catalog.version)
    check("物品 674", len(catalog.items) == 674, str(len(catalog.items)))
    check("生物枚举 169", len(catalog.mobs) == 169, str(len(catalog.mobs)))
    check("当前线 93 / 旧线 37 / Skyblock 33",
          (len(catalog.quests), len(catalog.old_quests), len(catalog.skyblock_quests))
          == (93, 37, 33),
          str((len(catalog.quests), len(catalog.old_quests), len(catalog.skyblock_quests))))
    check("Sky Whisp 任务不混入旧线",
          not any(q.npc == "SkyWhisp" for q in catalog.old_quests.values()))
    check("Sky Whisp 任务键前缀按当前线",
          all(q.line == "current" for q in catalog.skyblock_quests.values()))
    check("新物品已提取",
          all(name in catalog.items for name in (
              "Ice Arrow", "Ice Staff", "Star Beacon", "Narwhal Soul",
              "Christmas Present", "Lantern Block")))
    check("新生物名称与翻译",
          catalog.mobs["SkyWhisp"].en == "Sky Whisp"
          and catalog.mobs["Butterfly"].zh == "蝴蝶"
          and catalog.mobs["IronsideBeetle"].en == "Ironside Beetle")
    check("新任务奖励配方已提取",
          all(name in catalog.quest_recipes for name in
              ("Roots", "Unicorn of the Sea", "Frozen Kin", "Heart of Winter")))
    check("新当前线任务进入可选支线",
          all(t in questops.mainline_side_sets(questops.mainline(catalog), catalog)[1]
              for t in ("Frozen Kin", "Heart of Winter", "Unicorn of the Sea")))
    sample = catalog.skyblock_quests["The Moon City"]
    check("Skyblock biomestep 解析为收尾步骤",
          "urban" in sample.steps and "urban" in sample.finish_steps)
    for step in ("urban", "urban~end", "mech~end"):
        doc = model.SaveDoc.from_dict({"charName": "T", "Quest: The Moon City": step})
        codes = {i.code for i in validate.validate(doc, catalog)}
        check(f"Sky Whisp 进度键被识别：{step}",
              "I_QUEST_CUSTOM" not in codes and "W_QUEST_STEP" not in codes,
              str(codes))
    issues = validate.validate(model.SaveDoc.from_dict({
        "charName": "T", "Quest: The Moon City": "urban~end"}), catalog)
    check("Skyblock 任务不产生未知键/错误",
          not [i for i in issues if i.level == validate.ERROR or i.code in
               ("I_QUEST_CUSTOM", "W_QUEST_STEP")], str(issues))
    sandbox = validate.validate(model.SaveDoc.from_dict({
        "charName": "T", "Quest: The Moon City_sandbox": "urban~end",
        "Quest: The Moon City mech kill 110_sandbox": 2}), catalog)
    check("Skyblock 沙盒后缀键被识别",
          not [i for i in sandbox if i.code in
               ("I_QUEST_CUSTOM", "W_QUEST_STEP", "I_PROGRESS_TARGET", "W_UNKNOWN")],
          str([(i.code, i.key) for i in sandbox]))


def main() -> int:
    for title, fn in (("合成数据", test_synthetic), ("真实目录", test_real_catalog)):
        print(f"\n[{title}]")
        fn()
    print()
    if _failures:
        print(f"失败 {len(_failures)} 项：{_failures}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
