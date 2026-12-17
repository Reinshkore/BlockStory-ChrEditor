"""14.6 Sky Whisp 专用任务线页面与规划函数的回归测试。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gamedata  # noqa: E402
import model  # noqa: E402
import modeview  # noqa: E402
import questops  # noqa: E402
import validate  # noqa: E402

_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name + (f" {detail}" if detail and not cond else ""))
    if not cond:
        _failures.append(name)


def test_plans() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过 Sky Whisp 线检查")
        return
    chain = questops.skyblock_chain(catalog)
    check("Sky Whisp 33 环线性链", len(chain) == 33, str(len(chain)))
    check("链首尾与顺序",
          chain[0].title == "A Voice in the Void" and chain[2].title == "Roots"
          and chain[-1].title == "The Rest of Me",
          str([q.title for q in chain[:4]] + [chain[-1].title]))
    check("每环依赖前一环 #end",
          all(questops.dep_step(chain[i], chain[i - 1].title) == "#end"
              for i in range(1, len(chain))))

    sample = catalog.skyblock_quests["The Moon City"]
    check("群系步骤元数据", sample.biome_steps == ("urban",)
          and sample.finish_steps == ("urban", "mech"))
    check(" biome 步骤含 ~end",
          questops.is_biome_step(sample, "urban")
          and questops.is_biome_step(sample, "urban~end")
          and not questops.is_biome_step(sample, "mech"))
    check("Sky Whisp 步骤不含暗面结局",
          "#end_dark_side" not in questops.skyblock_steps(sample))

    targets = dict((q.title, t) for q, t in questops.skyblock_targets(chain, 3, "#start"))
    check("预设：前 3 个 #end、当前 #start、后续 #start",
          [targets[q.title] for q in chain[:5]] == ["#end", "#end", "#end", "#start", "#start"])
    full = dict((q.title, t) for q, t in questops.skyblock_targets(chain, 33))
    check("预设：33 环全部完成", all(v == "#end" for v in full.values()))
    bad = dict((q.title, t) for q, t in questops.skyblock_targets(chain, 3, "not-a-step"))
    check("预设：非法步骤回退 #start", bad["Making Land"] == "#start")

    doc = model.SaveDoc.from_dict({
        "charName": "T",
        "Quest: A Voice in the Void": "#end",
        "Quest: Fire and Water": "core",
        "Quest: Roots": "#start",
        "Quest: Making Land": "#end",
    })
    check("当前阶段为首个未完成任务", questops.current_skyblock_stage(doc, chain) == 1)
    check("识别后续缺口", questops.skyblock_completed_after_gap(doc, chain) == ["Making Land"])

    plan = questops.build_skyblock_plan(doc, chain, 3, "#start", catalog=catalog)
    check("应用预设清理后续任务与进度",
          plan.values["Quest: A Voice in the Void"] == "#end"
          and plan.values["Quest: Fire and Water"] == "#end"
          and plan.values["Quest: Roots"] == "#end"
          and plan.values["Quest: Making Land"] == "#start"
          and "Quest: Roots kill 0" not in plan.values)

    synced = questops.build_skyblock_plan(
        doc, chain, 3, "#start", catalog=catalog, sync_recipes=True)
    check("Sky Whisp 配方联动（Roots → Cauldron）",
          synced.values.get("Recipe: Cauldron") == 1
          and synced.metrics["recipes_changed"] >= 1)
    rollback = questops.build_skyblock_plan(
        model.SaveDoc.from_dict({**doc.values, "Recipe: Cauldron": 1}),
        chain, 2, "#start", catalog=catalog, sync_recipes=True)
    check("Sky Whisp 回退移除失效配方", "Recipe: Cauldron" not in rollback.values)

    # 单个任务编辑：将 The Moon City 的 biome 步骤写到 ~end。
    moon = catalog.skyblock_quests["The Moon City"]
    single = questops.build_quest_plan(doc, moon, "urban~end")
    check("Sky Whisp 单任务可写 biome 收尾步骤",
          single.values["Quest: The Moon City"] == "urban~end")


def _app(mode: str, line: str = "current", empty: bool = False):
    from streamlit.testing.v1 import AppTest
    suffix = {"story": "", "sandbox": "_sandbox"}.get(mode, "")
    if empty:
        full = {"charName": "T"}
    else:
        full = {
            "charName": "T",
            "Questline": 1 if line == "old" else 0,
            f"Quest: A Voice in the Void{suffix}": "#end",
            f"Quest: Fire and Water{suffix}": "core",
            f"Quest: Roots{suffix}": "#start",
            f"Quest: Making Land{suffix}": "#end",
            f"Quest: The Moon City{suffix}": "urban~end",
        }
    script = (
        "import sys, streamlit as st\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "st.session_state.editable = True\n"
        "st.session_state.lang = 'zh'\n"
        f"st.session_state.mode = {mode!r}\n"
        "st.session_state.nav = 'quests'\n"
        "import model, modeview, gamedata, validate\n"
        "from views import quests\n"
        f"full = model.SaveDoc.from_dict({full!r})\n"
        "doc = modeview.ModeViewDoc(full, st.session_state.mode)\n"
        "cat = gamedata.load_catalog()\n"
        "quests.render(doc, validate.validate(doc, cat))\n"
    )
    return AppTest.from_string(script, default_timeout=60).run()


def _section_options(at) -> list[str]:
    for control in at.segmented_control:
        options = getattr(control, "options", []) or []
        if "全部进度" in options:
            return list(options)
    return []


def _pick_section(at, value: str):
    for control in at.segmented_control:
        options = getattr(control, "options", []) or []
        if "全部进度" in options:
            control.set_value(value).run()
            return at
    raise AssertionError("section control not found")


def test_ui() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过 Sky Whisp 页面检查")
        return

    story = _app("story")
    check("当前线任务页无异常", not story.exception,
          str([e.value for e in story.exception]))
    opts = _section_options(story)
    check("当前线分区含 Sky Whisp 且位于全部进度之前",
          "Sky Whisp" in opts and opts.index("Sky Whisp") == opts.index("全部进度") - 1,
          str(opts))
    story = _pick_section(story, "sky")
    check("当前线内 Sky Whisp 分区无异常", not story.exception,
          str([e.value for e in story.exception]))
    texts = " ".join(m.value for m in story.markdown)
    check("显示世界存档边界提示", "不读取也不修改世界存档" in texts)
    check("说明任意任务启用模式均可加载", "任意模式" in texts and "skyblock" in texts)
    check("显示群系数据提示", "群系目标" in texts and "世界存档" in texts)
    check("显示连续缺口告警", "进度不连续" in texts and "Making Land" in texts)
    check("阶段滑块范围为 0–33",
          len(story.slider) == 1 and story.slider[0].max == 33 and story.slider[0].value == 1,
          str((story.slider[0].value, story.slider[0].max) if story.slider else None))
    check("下拉框为步骤与任务选择", len(story.selectbox) == 2,
          str([s.label for s in story.selectbox]))
    frames = [len(df.value) for df in story.dataframe]
    check("预览表含 33 环目标表", 33 in frames and frames[-1] == 33, str(frames))

    old = _app("story", line="old")
    check("旧线任务页无异常", not old.exception, str([e.value for e in old.exception]))
    old_opts = _section_options(old)
    check("旧线分区含 Sky Whisp 且位于全部进度之前",
          "Sky Whisp" in old_opts and old_opts.index("Sky Whisp") == old_opts.index("全部进度") - 1,
          str(old_opts))
    old = _pick_section(old, "sky")
    check("旧线内 Sky Whisp 分区无异常且可读统一前缀键",
          not old.exception and any("整条任务线预设" in m.value for m in old.markdown),
          str([e.value for e in old.exception]))

    sandbox = _app("sandbox")
    check("沙盒任务页无异常", not sandbox.exception,
          str([e.value for e in sandbox.exception]))
    sb_opts = _section_options(sandbox)
    check("沙盒分区为 Sky Whisp 与全部进度", sb_opts == ["Sky Whisp", "全部进度"],
          str(sb_opts))
    texts = " ".join(m.value for m in sandbox.markdown)
    check("沙盒说明不加载主/旧任务线", "沙盒模式不加载主线与旧任务线" in texts)
    check("沙盒页面直接显示 Sky Whisp 内容且无 Sandbox 切换按钮",
          "整条任务线预设" in texts
          and not any("Sandbox" in b.label for b in sandbox.button),
          str([b.label for b in sandbox.button]))
    check("沙盒群系/世界存档提示仍在",
          "不读取也不修改世界存档" in texts and "群系目标" in texts)
    check("沙盒缺口与 33 环预览",
          "进度不连续" in texts and 33 in [len(df.value) for df in sandbox.dataframe])

    empty = _app("sandbox", empty=True)
    check("空存档提示不加载 Sky Whisp",
          not empty.exception
          and any("还没有 Sky Whisp 任务键" in m.value for m in empty.markdown),
          str([m.value[:60] for m in empty.markdown][:5]))

    creative = _app("creative")
    check("创造模式提示任务系统关闭且不显示 Sky Whisp",
          not creative.exception
          and any("创造模式会关闭整个任务系统" in m.value for m in creative.markdown)
          and not _section_options(creative),
          str([m.value[:50] for m in creative.markdown][:5]))


def main() -> int:
    for title, fn in (("规划与补丁", test_plans), ("任务页分区", test_ui)):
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
