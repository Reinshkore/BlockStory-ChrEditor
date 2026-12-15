"""模组兼容回归：未知键类型不阻断保存、任务收尾步骤、目录外物品标记。

三项都来自 14.5.6 之后的实测：
- 模组给宠物加的新属性会被编辑器按规则族猜成 float，写成文本时不能拦保存；
- 动作型步骤在游戏里会多出一个 `<id>~end` 收尾步骤，存档里存的就是它；
- 运行时注册的物品不在资源目录里，界面必须看得出来。

全部在合成存档上运行，不读取也不写入真实存档。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gamedata  # noqa: E402
import model  # noqa: E402
import questops  # noqa: E402
import schema  # noqa: E402
import storage  # noqa: E402
import validate  # noqa: E402

_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        _failures.append(name)


def test_guessed_type_is_warning() -> None:
    """未登记的宠物属性：类型冲突只告警，且写盘不再被拦。"""
    spec = schema.spec_for("Drako(Clone) ModStat", {"Drako"})
    check("未登记宠物属性标记为推断", spec is not None and spec.guessed is True)
    check("推断类型仍是 float", spec is not None and spec.kind == "float")

    known = schema.spec_for("Drako(Clone) CurHealth", {"Drako"})
    check("已登记属性不是推断", known is not None and known.guessed is False)

    doc = model.SaveDoc.from_dict({
        "charName": "Tester",
        "Drako(Clone) ModStat": "hello",
        "Drako(Clone) CurHealth": 10.0,
    })
    issues = validate.validate(doc)
    guess = [i for i in issues if i.key == "Drako(Clone) ModStat"]
    check("未登记键给出 W_TYPE_GUESS", [i.code for i in guess] == ["W_TYPE_GUESS"],
          str([(i.code, i.level) for i in guess]))
    check("W_TYPE_GUESS 只是警告", all(i.level == validate.WARN for i in guess))
    check("不再产生 E_TYPE",
          not any(i.code == "E_TYPE" and i.key == "Drako(Clone) ModStat" for i in issues))

    errors = [i for i in issues if i.level == validate.ERROR]
    check("这组数据没有阻断性错误", not errors, str([(i.code, i.key) for i in errors]))

    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / "Modded.chr"
        path.write_text(doc.serialize(), encoding="utf-8")
        result = storage.write_save(doc, path)
        check("带推断类型冲突也能写盘", result.path == path, str(result))
        again = storage.read_save(path)
        check("写盘后值原样保留", again.get("Drako(Clone) ModStat") == "hello",
              repr(again.get("Drako(Clone) ModStat")))


def test_known_type_still_blocks() -> None:
    """已登记的键类型不符仍然阻断保存——降级只针对推断出来的规格。"""
    doc = model.SaveDoc.from_dict({"charName": "Tester", "Drako(Clone) CurHealth": "oops"})
    issues = validate.validate(doc)
    check("已登记键仍是 E_TYPE",
          any(i.code == "E_TYPE" and i.key == "Drako(Clone) CurHealth" for i in issues),
          str([(i.code, i.key) for i in issues]))

    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / "Broken.chr"
        path.write_text(doc.serialize(), encoding="utf-8")
        try:
            storage.write_save(doc, path)
        except storage.SaveError as exc:
            check("写盘被阻断", exc.stage == "validate", f"{exc.stage}: {exc}")
        else:
            check("写盘被阻断", False, "写入没有被拒绝")


def test_finish_steps() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        check("目录可用", False, catalog.error)
        return

    quest = catalog.quests.get("Otherworldly Visitors")
    check("目录里有该任务", quest is not None)
    if quest is None:
        return
    check("动作型步骤被识别", "daily" in quest.finish_steps, str(quest.finish_steps))

    check("收尾步骤合法", not validate.value_is_invalid_step("daily~end", quest))
    check("未声明的收尾步骤仍非法",
          validate.value_is_invalid_step("nope~end", quest))
    check("普通步骤仍合法", not validate.value_is_invalid_step("#start", quest))

    editable = questops.editable_steps(quest)
    check("可写步骤包含收尾步骤", "daily~end" in editable, str(editable))
    check("收尾步骤紧跟所属步骤",
          editable.index("daily~end") == editable.index("daily") + 1, str(editable))
    check("主线步骤表同样包含", "daily~end" in questops.valid_steps(quest))
    check("收尾步骤沿用所属步骤的目标",
          questops.step_targets(quest, "daily~end") == questops.step_targets(quest, "daily"),
          str(questops.step_targets(quest, "daily~end")))

    doc = model.SaveDoc.from_dict({
        "charName": "Tester",
        "Quest: Otherworldly Visitors": "daily~end",
    })
    issues = validate.validate(doc, catalog=catalog)
    check("收尾状态不再报 W_QUEST_STEP",
          not any(i.code == "W_QUEST_STEP" for i in issues),
          str([(i.code, i.key, i.params) for i in issues]))

    plan = questops.build_quest_plan(doc, quest, "daily~end")
    questops.apply_plan(doc, plan)
    check("收尾步骤可以原样写回",
          doc.get("Quest: Otherworldly Visitors") == "daily~end",
          repr(doc.get("Quest: Otherworldly Visitors")))

    # 收尾步骤不属于任何已声明的 id 时，计划仍应拒绝。
    try:
        questops.build_quest_plan(doc, quest, "nope~end")
    except ValueError:
        check("未声明的收尾步骤被拒绝", True)
    else:
        check("未声明的收尾步骤被拒绝", False, "build_quest_plan 没有抛错")


def test_unknown_item_mark() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        check("目录可用", False, catalog.error)
        return

    known = next(iter(catalog.items))
    label = catalog.item_label(known, "en")
    check("目录内物品不加星号", not label.startswith("*"), label)
    check("目录外物品加星号",
          catalog.item_label("Carbon Crystal Sword", "en") == "*Carbon Crystal Sword",
          catalog.item_label("Carbon Crystal Sword", "en"))
    check("目录外物品不查生成器分支",
          catalog.item_label("Carbon Crystal Sword", "zh", 3) == "*Carbon Crystal Sword")
    check("is_spawner 对未知物品为假", catalog.is_spawner("Carbon Crystal Sword") is False)


def test_guessed_specs_do_not_rewrite_values() -> None:
    """推断规格不能反过来改写数据：整理不规范化它，编辑控件按实际类型渲染。"""
    import tidy

    doc = model.SaveDoc.from_dict({
        "charName": "Tester",
        "Drako(Clone) ModStat": "hello",   # 推断为 float，实际是文本
        "Max Health": 100,                 # 已登记的 float 键写了整数
    })
    plan = tidy.build_plan(doc, tidy.TidyOptions())
    check("整理不改写推断键",
          plan.new_values["Drako(Clone) ModStat"] == "hello",
          repr(plan.new_values["Drako(Clone) ModStat"]))
    check("已登记键仍被规范化",
          isinstance(plan.new_values["Max Health"], float),
          repr(plan.new_values["Max Health"]))

    from views import fields as fields_view

    guessed = schema.spec_for("Drako(Clone) ModStat", {"Drako"})
    known = schema.spec_for("Drako(Clone) CurHealth", {"Drako"})
    check("编辑控件按实际类型渲染", fields_view._edit_kind(guessed, "hello") == "str")
    check("类型一致时仍按规格", fields_view._edit_kind(known, 10.0) == "float")
    check("无规格时按实际类型", fields_view._edit_kind(None, 3) == "int")


def main() -> int:
    for title, fn in (("推断类型只告警", test_guessed_type_is_warning),
                      ("已登记类型仍阻断", test_known_type_still_blocks),
                      ("推断规格不改写数据", test_guessed_specs_do_not_rewrite_values),
                      ("任务收尾步骤", test_finish_steps),
                      ("目录外物品标记", test_unknown_item_mark)):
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
