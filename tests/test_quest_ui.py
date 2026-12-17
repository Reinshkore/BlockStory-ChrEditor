"""任务页与重置页的界面告警/重复展示回归（AppTest）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gamedata  # noqa: E402

_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  ok   " if cond else "  FAIL ") + name + (f" {detail}" if detail and not cond else ""))
    if not cond:
        _failures.append(name)


def _run(body: str):
    from streamlit.testing.v1 import AppTest
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "import streamlit as st\n"
        "st.session_state.editable = True\n"
        "st.session_state.lang = 'zh'\n"
        "st.session_state.mode = 'normal'\n"
        "st.session_state.nav = 'reset'\n"
        + body
    )
    return AppTest.from_string(script, default_timeout=60).run()


def test_reset_after_once() -> None:
    at = _run(
        "import model\n"
        "from views import reset_page\n"
        "doc = model.SaveDoc.from_dict({'charName': 'T', 'Current Level': 10, "
        "'Current Experience': 0, 'Skill Points': 0, 'Purchased Skill Points': 0})\n"
        "reset_page.render(doc, [])\n"
    )
    check("重置页无异常", not at.exception, str([e.value for e in at.exception]))
    headings = [m.value for m in at.markdown if "操作后" in m.value]
    check("重置页只出现一个操作后信息框", len(headings) == 1, str(len(headings)))
    check("重置页操作后等级按游戏内显示 +1",
          any(">11</div>" in m.value for m in at.markdown),
          str([m.value[:120] for m in at.markdown if "等级" in m.value]))


def test_quest_warnings_visible() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过任务页告警检查")
        return
    at = _run(
        "import model\n"
        "from views import quests\n"
        "doc = model.SaveDoc.from_dict({'charName': 'T', "
        "'Quest: Final Battle Dialog': '#end', 'Quest: Trial of Oblivion Rematch': '#end'})\n"
        "quests.render(doc, [])\n"
    )
    check("任务页无异常", not at.exception, str([e.value for e in at.exception]))
    warns = [m.value for m in at.markdown if "bs-warnbox" in m.value]
    check("当前存档异常在任务页顶部告警",
          any("当前存档存在异常任务状态" in w for w in warns), str(warns[:3]))
    check("重赛任务关闭警告可见",
          any("Final Battle Dialog" in w for w in warns)
          and any("Trial of Oblivion Rematch" in w for w in warns), str(warns[:5]))


def test_quest_sections_and_modes() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过任务分区检查")
        return
    at = _run(
        "import model, modeview, gamedata, validate\n"
        "from views import quests\n"
        "st.session_state.mode = 'story'\n"
        "cat = gamedata.load_catalog()\n"
        "full = model.SaveDoc.from_dict({'charName': 'T', 'Questline': 0, "
        "'Quest: Frozen Kin': '#end', 'Quest: Open Season': '#end'})\n"
        "doc = modeview.ModeViewDoc(full, 'story')\n"
        "quests.render(doc, validate.validate(doc, cat))\n"
    )
    check("当前线任务页无异常", not at.exception, str([e.value for e in at.exception]))
    opts = list(getattr(at.segmented_control[0], "options", []) or [])
    check("当前线分区含 Sky Whisp 且在全部进度之前",
          "Sky Whisp" in opts and opts.index("Sky Whisp") == opts.index("全部进度") - 1,
          str(opts))
    mode_ctrl = next((c for c in at.segmented_control
                      if getattr(c, "key", "").startswith("q_optional_mode_")), None)
    check("可选支线状态默认最小变动并含四种选项",
          mode_ctrl is not None and mode_ctrl.value == "minimal"
          and list(getattr(mode_ctrl, "options", []) or [])
          == ["最小变动", "能够接取", "已经完成", "不作修改"],
          str((getattr(mode_ctrl, "value", None),
               getattr(mode_ctrl, "options", None))))
    at.segmented_control[0].set_value("side").run()
    check("支线分区渲染无 NameError", not at.exception,
          str([e.value for e in at.exception]))
    at.segmented_control[0].set_value("sky").run()
    check("Sky Whisp 分区渲染无异常", not at.exception,
          str([e.value for e in at.exception]))


def test_overview_level_display() -> None:
    at = _run(
        "import model\n"
        "from views import overview\n"
        "doc = model.SaveDoc.from_dict({'charName': 'T', 'Current Level': 10})\n"
        "overview.render(doc, [])\n"
        "st.session_state.raw_level = doc.get('Current Level')\n"
    )
    check("概览页无异常", not at.exception, str([e.value for e in at.exception]))
    level = next((m for m in at.metric if m.label == "等级"), None)
    check("概览显示游戏内等级 = 存档值 + 1",
          level is not None and level.value == "11",
          str((level.value, getattr(level, "help", "")) if level else None))
    check("概览等级问号提示说明 +1 关系",
          level is not None and "存档值 +1" in str(getattr(level, "help", ""))
          and "10" in str(getattr(level, "help", "")) and "11" in str(getattr(level, "help", "")),
          str(getattr(level, "help", "")))
    check("概览不改动真实储存值", at.session_state["raw_level"] == 10)


def test_mainline_ending_ui() -> None:
    catalog = gamedata.load_catalog()
    if catalog.error:
        print("  skip  未安装游戏，跳过终局选项检查")
        return
    import questops
    from streamlit.testing.v1 import AppTest
    chain = questops.mainline(catalog)

    def run(finale: str):
        keys = {f"Quest: {q.title}": "#end" for q in chain}
        keys["Quest: The Grand Finale"] = finale
        script = (
            "import sys, streamlit as st\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "st.session_state.editable = True\n"
            "st.session_state.lang = 'zh'\n"
            "st.session_state.mode = 'story'\n"
            "import model, modeview, gamedata, validate\n"
            "from views import quests\n"
            "cat = gamedata.load_catalog()\n"
            f"doc = modeview.ModeViewDoc(model.SaveDoc.from_dict({{'charName': 'T', **{keys!r}}}), 'story')\n"
            "quests.render(doc, validate.validate(doc, cat))\n"
        )
        return AppTest.from_string(script, default_timeout=60).run()

    def ending_target(at) -> str:
        for df in at.dataframe:
            if len(df.value) == len(chain):
                return str(df.value.iloc[-1].get("目标步骤"))
        return ""

    guardian = run("#end")
    check("19/19 守护结局页无异常", not guardian.exception,
          str([e.value for e in guardian.exception]))
    ending = next((c for c in guardian.segmented_control
                   if "守护结局" in (getattr(c, "options", []) or [])), None)
    check("19/19 出现结局选择并默认守护结局",
          ending is not None and ending.value == "#end"
          and list(ending.options) == ["守护结局", "黑暗结局"]
          and ending_target(guardian) == "#end",
          str((getattr(ending, "value", None), getattr(ending, "options", None),
               ending_target(guardian))))

    dark = run("#end_dark_side")
    check("19/19 黑暗结局存档默认选中黑暗结局且预览写 #end_dark_side",
          not dark.exception
          and (dark_ending := next((c for c in dark.segmented_control
                                    if "守护结局" in (getattr(c, "options", []) or [])), None))
          is not None
          and dark_ending.value == "#end_dark_side"
          and ending_target(dark) == "#end_dark_side",
          str(([e.value for e in dark.exception],
               getattr(locals().get("dark_ending"), "value", None),
               ending_target(dark))))


def main() -> int:
    for title, fn in (("重置页信息框", test_reset_after_once),
                      ("任务页异常告警", test_quest_warnings_visible),
                      ("任务分区与可选模式", test_quest_sections_and_modes),
                      ("概览等级显示", test_overview_level_display),
                      ("主线终局选项", test_mainline_ending_ui)):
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
