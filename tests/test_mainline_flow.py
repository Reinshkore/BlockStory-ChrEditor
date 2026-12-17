"""主线阶段与支线联动（必做门控、可选支线、交棒步骤）的回归测试。

不依赖本机安装游戏的部分使用合成任务定义；真实 14.5.6 目录相关断言在
未安装游戏时自动跳过。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gamedata  # noqa: E402
import model  # noqa: E402
import questops  # noqa: E402
import validate  # noqa: E402

_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name + (f" {detail}" if detail and not cond else ""))
    if not cond:
        _failures.append(name)


def _synthetic_catalog() -> gamedata.Catalog:
    Q = gamedata.QuestDef
    G = gamedata.QuestGate
    quests = {
        "M1": Q("M1", "Wizard", False, steps=("#start", "a", "b")),
        "M2": Q("M2", "Wizard", False, deps=("M1",), steps=("#start", "talk", "c", "d"),
                gates=(G("c", "Req", "#end"), G("c", "Forced", "wizard"),
                       G("c", "Stuck", "#end"))),
        "Req": Q("Req", "Wizard", False, deps=("M1",), dep_steps=("a",), steps=("#start", "x")),
        "Forced": Q("Forced", "Wizard", False, deps=("Chain",), dep_steps=("final",),
                    steps=("#start", "wizard", "finish")),
        "Chain": Q("Chain", "Wizard", False, deps=("M2",), dep_steps=("talk",),
                   steps=("#start", "final")),
        "Stuck": Q("Stuck", "Wizard", False, deps=("M1",), dep_steps=("b",), steps=("#start",)),
        "Opt1": Q("Opt1", "Wizard", False, deps=("M1",), steps=("#start", "talk")),
        "Opt2": Q("Opt2", "Wizard", False, deps=("Opt1",), dep_steps=("talk",), steps=("#start",)),
        "Opt3": Q("Opt3", "Wizard", False, deps=("Opt2",), steps=("#start",)),
        "Free": Q("Free", "Wizard", False, steps=("#start",)),
    }
    return gamedata.Catalog(quests=quests,
                            quest_recipes={k: q.recipes for k, q in quests.items() if q.recipes})


def test_synthetic() -> None:
    catalog = _synthetic_catalog()
    chain = questops.mainline(catalog)
    # 合成链到不了真正的终章，直接按依赖构造两条链验证 mainline_targets。
    m1, m2 = catalog.quests["M1"], catalog.quests["M2"]
    doc = model.SaveDoc.from_dict({"charName": "T"})

    targets = {q.title: t for q, t in questops.mainline_targets([m1, m2], 1, "talk")}
    check("交棒步骤：下一环 #start 时前一环停在依赖步骤", targets["M1"] == "#end")
    # 用 M1 作为当前阶段；M2 的步骤门控挂在 M2 上，这里单独用 [M1, M2] 测试。
    stage = 1
    available = questops.build_mainline_plan(
        doc, [m1, m2], stage, "c", catalog=catalog, optional_mode="available")
    # M2 的依赖要求 M1 #end；stage=1 step=c 时前一环 M1 已完成（非 start）。
    check("当前阶段之前的主线完成", available.values["Quest: M1"] == "#end")
    check("门控已到的支线可接取", available.values["Quest: Req"] == "#start"
          or available.values["Quest: Req"] == "#end")
    check("被精确步骤卡住的必做支线强制完成",
          available.values["Quest: Stuck"] == "#end", str(available.values))
    check("门控要求非终点的支线写到指定步骤",
          available.values["Quest: Forced"] == "wizard", str(available.values))
    check("强制步骤支线的前置闭包完成",
          available.values["Quest: Chain"] == "#end")
    check("可选支线可接取模式保持未开始",
          available.values["Quest: Opt1"] == "#start"
          and available.values["Quest: Opt2"] == "#start"
          and available.values["Quest: Opt3"] == "#start")
    check("指标区分必做与可选支线",
          "Stuck" in available.metrics["side_mandatory"]
          and "Opt1" in available.metrics["side_optional"])

    earlier = questops.build_mainline_plan(
        doc, [m1, m2], stage, "talk", catalog=catalog, optional_mode="available")
    check("仍停在门控之前时必做支线保持未开始",
          earlier.values["Quest: Stuck"] == "#start"
          and earlier.values["Quest: Forced"] == "#start", str(earlier.values))
    check("前置主线步骤精确满足时可接取", earlier.values["Quest: Req"] == "#start")

    completed = questops.build_mainline_plan(
        doc, [m1, m2], stage, "c", catalog=catalog, optional_mode="completed")
    check("可选支线已完成模式含可选前置闭包",
          completed.values["Quest: Opt1"] == "#end"
          and completed.values["Quest: Opt2"] == "#end"
          and completed.values["Quest: Opt3"] == "#end", str(completed.values))

    dark = questops.build_mainline_plan(
        doc, [m1, m2], 2, "#end", catalog=catalog, ending="#end_dark_side")
    check("终局选项：黑暗结局写最后一环 #end_dark_side",
          dark.values["Quest: M2"] == "#end_dark_side"
          and dark.values["Quest: M1"] == "#end"
          and dark.metrics["ending"] == "#end_dark_side", str(dark.values))
    try:
        questops.build_mainline_plan(doc, [m1, m2], 2, "#end", catalog=catalog,
                                     ending="#bogus")
    except ValueError:
        check("拒绝未知结局", True)
    else:
        check("拒绝未知结局", False)

    total = questops.build_mainline_plan(
        doc, [m1, m2], 2, "#end", catalog=catalog, optional_mode="available")
    check("主线全部完成时可选支线仍可接取",
          total.values["Quest: Opt1"] == "#start"
          and total.values["Quest: Opt2"] == "#start")
    completed_all = questops.build_mainline_plan(
        doc, [m1, m2], 2, "#end", catalog=catalog, optional_mode="completed")
    check("主线全部完成后可选闭包全部完成",
          completed_all.values["Quest: Opt1"] == "#end"
          and completed_all.values["Quest: Opt2"] == "#end"
          and completed_all.values["Quest: Opt3"] == "#end")

    # 最小变动（默认）与不作修改：保留可选支线状态，仅最小变动按回退重置。
    opt_doc = model.SaveDoc.from_dict({
        "charName": "T", "Quest: Opt1": "#end", "Quest: Opt2": "#end",
        "Quest: Opt3": "#end", "Quest: Opt1 talk kill 1": 3,
    })
    keep_forward = questops.build_mainline_plan(
        opt_doc, [m1, m2], 2, "#end", catalog=catalog)
    check("最小变动默认保留仍解锁的可选支线与计数",
          keep_forward.values["Quest: Opt1"] == "#end"
          and keep_forward.values["Quest: Opt2"] == "#end"
          and keep_forward.values["Quest: Opt3"] == "#end"
          and keep_forward.values["Quest: Opt1 talk kill 1"] == 3
          and keep_forward.metrics["side_optional"] == {},
          str(keep_forward.metrics["side_optional"]))
    rolled = questops.build_mainline_plan(
        opt_doc, [m1, m2], 0, "#start", catalog=catalog)
    check("最小变动在主线回退时重置不再解锁的可选支线",
          rolled.values["Quest: Opt1"] == "#start"
          and rolled.values["Quest: Opt2"] == "#start"
          and rolled.values["Quest: Opt3"] == "#start"
          and "Quest: Opt1 talk kill 1" not in rolled.values
          and rolled.metrics["side_optional"] == {
              "Opt1": "#start", "Opt2": "#start", "Opt3": "#start"},
          str(rolled.metrics["side_optional"]))
    untouched = questops.build_mainline_plan(
        opt_doc, [m1, m2], 0, "#start", catalog=catalog, optional_mode="keep")
    check("不作修改保留所有可选支线与计数",
          untouched.values["Quest: Opt1"] == "#end"
          and untouched.values["Quest: Opt2"] == "#end"
          and untouched.values["Quest: Opt3"] == "#end"
          and untouched.values["Quest: Opt1 talk kill 1"] == 3
          and untouched.metrics["side_optional"] == {}
          and all("Opt" not in change.key for change in untouched.changes),
          str([c.key for c in untouched.changes]))

    try:
        questops.build_mainline_plan(doc, [m1], 1, "#end", catalog=catalog,
                                     optional_mode="bogus")
    except ValueError:
        check("拒绝未知可选模式", True)
    else:
        check("拒绝未知可选模式", False)


def test_real_catalog() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过真实目录检查")
        return
    chain = questops.mainline(catalog)
    check("当前主线 19 环", len(chain) == 19, str(len(chain)))
    doc = model.SaveDoc.from_dict({"charName": "T"})

    def targets(stage, step):
        return dict((q.title, t) for q, t in questops.mainline_targets(chain, stage, step))

    t5 = targets(5, "#start")
    check("Dragon Boots 起始停在 Dragon Lord@betray",
          t5["Dragon Lord"] == "betray" and t5["Dragon Boots"] == "#start")
    check("Dragon Boots 已推进则 Dragon Lord 完成", targets(5, "intro1")["Dragon Lord"] == "#end")
    check("Dragon Helmet 起始要求 Dragon Boots@final",
          targets(6, "#start")["Dragon Boots"] == "final")
    t18 = targets(18, "decline")
    check("终章拒绝路线保持 Maturation@right_choice",
          t18["The Maturation of the Dragon"] == "right_choice")
    check("终章早期步骤保持 Maturation@waiting",
          targets(18, "finale")["The Maturation of the Dragon"] == "waiting"
          and targets(18, "ask_join")["The Maturation of the Dragon"] == "waiting")
    check("终章接受路线结束 Maturation",
          targets(18, "accept")["The Maturation of the Dragon"] == "#end")
    check("终章坏结局完成终章", targets(18, "#end_dark_side")["The Grand Finale"] == "#end_dark_side")

    handoff = model.SaveDoc.from_dict({
        "charName": "T",
        **{f"Quest: {q.title}": "#end" for q in chain[:4]},
        "Quest: Dragon Lord": "betray",
        "Quest: Dragon Boots": "#start",
    })
    check("识别交棒状态为下一主线阶段",
          questops.current_mainline_stage(handoff, chain) == 5)
    ending = model.SaveDoc.from_dict({
        "charName": "T",
        **{f"Quest: {q.title}": "#end" for q in chain[:17]},
        "Quest: The Maturation of the Dragon": "right_choice",
        "Quest: The Grand Finale": "decline",
    })
    check("识别终章支线收尾步骤", questops.current_mainline_stage(ending, chain) == 18)

    ask = questops.build_mainline_plan(doc, chain, 3, "ask_thief", catalog=catalog)
    check("ask_thief 时 Potion Apprentice 可接取",
          ask.values["Quest: Potion Apprentice"] == "#start")
    wait = questops.build_mainline_plan(doc, chain, 3, "wait_thief1", catalog=catalog)
    check("越过 ask_thief 后 Potion Apprentice 完成",
          wait.values["Quest: Potion Apprentice"] == "#end")
    check("waiting1 时 Viking Introduction 已完成",
          questops.build_mainline_plan(doc, chain, 3, "waiting1", catalog=catalog)
          .values["Quest: Viking Introduction"] == "#end")

    med = questops.build_mainline_plan(doc, chain, 4, "meditate", catalog=catalog)
    check("meditate 时 Explosive Knowledge 写到 wizard",
          med.values["Quest: Explosive Knowledge"] == "wizard")
    check("meditate 强制闭包补齐 Pillage Victim 链",
          all(med.values[f"Quest: {t}"] == "#end" for t in
              ("Staking Claim", "Warrior Offense", "Monster Troubles", "Pillage Victim")))
    fuza = questops.build_mainline_plan(doc, chain, 14, "fuza", catalog=catalog)
    check("Fuza 门控处可接取", fuza.values["Quest: Fuza"] == "#start")
    check("越过后 Fuza 完成",
          questops.build_mainline_plan(doc, chain, 15, "#start", catalog=catalog)
          .values["Quest: Fuza"] == "#end")

    stage11_avail = questops.build_mainline_plan(
        doc, chain, 11, "#start", catalog=catalog, optional_mode="available")
    opt_avail = stage11_avail.metrics["side_optional"]
    check("可选支线数量 32（14.6 新增 3 个）", len(opt_avail) == 32, str(len(opt_avail)))
    check("可接取模式可选支线未开始", all(v == "#start" for v in opt_avail.values()))
    check("必做支线数量 15", len(stage11_avail.metrics["side_mandatory"]) == 15)
    stage11_done = questops.build_mainline_plan(
        doc, chain, 11, "#start", catalog=catalog, optional_mode="completed")
    opt_done = stage11_done.metrics["side_optional"]
    check("已完成模式只处理当前已解锁的可选支线",
          sum(v != "#start" for v in opt_done.values()) == 27
          and opt_done["Quantum Theory"] == "#end"
          and opt_done["Open Season"] == "#end"
          and all(opt_done[t] == "#end" for t in
                  ("Frozen Kin", "Heart of Winter", "Unicorn of the Sea")), str(opt_done))
    check("尚未随主线解锁的可选支线保持未开始",
          opt_done["Trial of Oblivion"] == "#start" and opt_done["The Dark Spirit"] == "#start",
          str((opt_done["Trial of Oblivion"], opt_done["The Dark Spirit"])))
    check("终章完成时可接取模式把触发过的 The Dark Spirit 置为可进行",
          questops.build_mainline_plan(
              doc, chain, 19, "#end", catalog=catalog,
              optional_mode="available").values["Quest: The Dark Spirit"] == "mati")
    check("终章完成后已完成模式包含 The Dark Spirit",
          questops.build_mainline_plan(
              doc, chain, 19, "#end", catalog=catalog,
              optional_mode="completed").values["Quest: The Dark Spirit"] == "#end")

    # 重复挑战任务：不应写入 #end，应停在可再次对话触发挑战的待机步骤。
    repeat_expected = {
        "Final Battle Dialog": "defeat",
        "The First Dragon Rematch": "#start",
        "Trial of Oblivion Rematch": "#start",
    }
    check("识别三个可重复挑战任务及其待机步骤",
          {t: catalog.quests[t].repeat_step for t in repeat_expected} == repeat_expected,
          str({t: (catalog.quests[t].repeatable, catalog.quests[t].repeat_step)
               for t in repeat_expected}))
    done_all = questops.build_mainline_plan(
        doc, chain, 19, "#end", catalog=catalog, optional_mode="completed")
    check("可选支线已完成模式对重复挑战写待机步骤",
          all(done_all.values.get(f"Quest: {t}") == step
              for t, step in repeat_expected.items()),
          str({t: done_all.values.get(f"Quest: {t}") for t in repeat_expected}))
    check("已完成模式不产生重复任务关闭异常",
          not [a for a in questops.audit_quests(done_all.values, catalog)
               if a.code == "W_QUEST_REPEAT_CLOSED"])
    for title, ready in repeat_expected.items():
        quest = catalog.quests[title]
        side = questops.build_side_plan(doc, quest, "complete")
        check(f"单任务设为完成写待机步骤：{title}",
              side.values[f"Quest: {title}"] == ready)
        single = questops.build_quest_plan(doc, quest, "#end")
        check(f"步骤编辑选 #end 时映射为待机步骤：{title}",
              single.values[f"Quest: {title}"] == ready)
    available_all = questops.build_mainline_plan(
        doc, chain, 19, "#end", catalog=catalog, optional_mode="available")
    check("可接取模式不把重复任务写成 #end",
          all(available_all.values.get(f"Quest: {t}") != "#end"
              for t in repeat_expected))

    closed = model.SaveDoc.from_dict({
        "charName": "T",
        "Quest: Final Battle Dialog": "#end",
        "Quest: Trial of Oblivion Rematch": "#end",
    })
    audit = questops.audit_quests(closed.values, catalog)
    check("当前存档重复任务被关闭时告警",
          {a.params["title"] for a in audit if a.code == "W_QUEST_REPEAT_CLOSED"}
          == {"Final Battle Dialog", "Trial of Oblivion Rematch"})
    check("校验引擎包含重复任务关闭警告",
          "W_QUEST_REPEAT_CLOSED" in {i.code for i in validate.validate(closed, catalog)})

    broken = model.SaveDoc.from_dict({
        "charName": "T",
        **{f"Quest: {q.title}": "#end" for q in chain[:5]},
        "Quest: Dragon Boots": "#start",
    })
    dep_audit = questops.audit_quests(broken.values, catalog)
    check("主线交棒步骤被写成 #end 时告警下一环无法接取",
          any(a.code == "W_MAINLINE_DEP" and a.params["title"] == "Dragon Boots"
              and a.params["need"] == "betray" for a in dep_audit), str(dep_audit))

    med_doc = model.SaveDoc.from_dict(questops.build_mainline_plan(
        doc, chain, 4, "meditate", catalog=catalog).values)
    med_doc.values["Quest: Explosive Knowledge"] = "#end"
    gate_audit = questops.audit_quests(med_doc.values, catalog)
    check("门控所需支线被写成 #end 时告警主线卡住",
          any(a.code == "W_QUEST_GATE_BLOCKED"
              and a.params["quest"] == "Explosive Knowledge"
              and a.params["need"] == "wizard" for a in gate_audit), str(gate_audit))

    normal_anomalies = []
    for stage in range(len(chain) + 1):
        step = "#end" if stage == len(chain) else "#start"
        for mode in ("minimal", "available", "completed", "keep"):
            plan = questops.build_mainline_plan(
                doc, chain, stage, step, catalog=catalog, optional_mode=mode)
            normal_anomalies.extend(
                (stage, mode, a.code) for a in questops.audit_quests(plan.values, catalog))
    check("常规主线预设不产生异常状态", not normal_anomalies, str(normal_anomalies[:5]))
    finish_step = questops.build_mainline_plan(doc, chain, 4, "ask_fire~end", catalog=catalog)
    check("收尾步骤不被误判为越过交棒步骤",
          not questops.audit_quests(finish_step.values, catalog))

    guardian = questops.build_mainline_plan(doc, chain, 19, "#end", catalog=catalog)
    check("19/19 默认守护结局", guardian.values["Quest: The Grand Finale"] == "#end"
          and guardian.values["Quest: The Maturation of the Dragon"] == "#end"
          and guardian.metrics["ending"] == "#end")
    dark = questops.build_mainline_plan(
        doc, chain, 19, "#end", catalog=catalog, ending="#end_dark_side")
    check("19/19 可选黑暗结局",
          dark.values["Quest: The Grand Finale"] == "#end_dark_side"
          and dark.values["Quest: The Maturation of the Dragon"] == "#end"
          and all(dark.values[f"Quest: {q.title}"] == "#end" for q in chain[:-1])
          and dark.metrics["ending"] == "#end_dark_side")
    dark_targets = dict((q.title, t) for q, t in
                        questops.mainline_targets(chain, 19, "#end",
                                                  ending="#end_dark_side"))
    check("目标表最后一环为黑暗结局",
          dark_targets["The Grand Finale"] == "#end_dark_side"
          and all(v == "#end" for k, v in dark_targets.items()
                  if k != "The Grand Finale"))
    check("黑暗结局不产生异常状态",
          not questops.audit_quests(dark.values, catalog))
    dark_doc = model.SaveDoc.from_dict({
        "charName": "T",
        **{f"Quest: {q.title}": "#end" for q in chain},
        "Quest: The Grand Finale": "#end_dark_side",
    })
    check("识别黑暗结局为 19/19 完成",
          questops.current_mainline_stage(dark_doc, chain) == len(chain))
    dark_completed = questops.build_mainline_plan(
        doc, chain, 19, "#end", catalog=catalog,
        optional_mode="completed", ending="#end_dark_side")
    check("黑暗结局与可选支线模式兼容",
          dark_completed.values["Quest: The Grand Finale"] == "#end_dark_side"
          and not questops.audit_quests(dark_completed.values, catalog))


def main() -> int:
    for title, fn in (("合成任务线", test_synthetic), ("本机目录", test_real_catalog)):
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
