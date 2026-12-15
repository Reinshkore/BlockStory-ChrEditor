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


def main() -> int:
    for title, fn in (("重置页信息框", test_reset_after_once),
                      ("任务页异常告警", test_quest_warnings_visible)):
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
