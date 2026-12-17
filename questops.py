"""任务快捷编辑：主线阶段、支线完成/重置、日常次数。

所有操作先在完整键表的副本上预演，应用时只产生一个撤销点。
这里允许补齐游戏约定的 `Quest:` / `Quest Complete:` 键；字段页仍禁止任意新增键。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from gamedata import Catalog, QuestDef
from model import Change, SaveDoc, kind_of
import schema

MAINLINE_END = "The Grand Finale"
MAINLINE_START = "Tutorial"


@dataclass
class QuestPlan:
    op: str
    values: dict[str, Any]
    order: list[str]
    changes: list[Change] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def modified(self) -> int:
        return sum(c.kind == "modify" for c in self.changes)

    @property
    def added(self) -> int:
        return sum(c.kind == "add" for c in self.changes)

    @property
    def removed(self) -> int:
        return sum(c.kind == "remove" for c in self.changes)


def quest_name(quest: QuestDef, lang: str) -> str:
    translated = {"zh": quest.zh, "ru": quest.ru, "pt": quest.pt, "es": quest.es}.get(lang, "")
    name = translated or quest.en or quest.title
    return f"{name} — {quest.title}" if name != quest.title else quest.title


def repeat_ready_step(quest: QuestDef) -> str:
    """可重复任务“可以再次对话触发”时应停留的步骤；非重复任务返回空串。"""
    if not getattr(quest, "repeatable", False):
        return ""
    return getattr(quest, "repeat_step", "") or "#start"


@dataclass(frozen=True)
class QuestAnomaly:
    """任务状态异常：游戏内可能无法接取主线、无法触发重赛等。"""

    code: str
    key: str
    params: dict[str, Any] = field(default_factory=dict)


def mainline(catalog: Catalog) -> list[QuestDef]:
    """沿终章的前置依赖回推主线；不把猎人悬赏等同长支线混进来。"""
    chain: list[QuestDef] = []
    seen: set[str] = set()
    title = MAINLINE_END
    while title in catalog.quests and title not in seen:
        seen.add(title)
        quest = catalog.quests[title]
        chain.append(quest)
        if title == MAINLINE_START:
            break
        # 当前主线每一环都只有一个前置；若未来出现多前置，选择已能回到 Tutorial 的分支。
        candidates = [catalog.quests[d] for d in quest.deps if d in catalog.quests]
        title = candidates[0].title if candidates else ""
    chain.reverse()
    if not chain or chain[0].title != MAINLINE_START:
        return []
    return chain


def dep_step(quest: QuestDef, dep: str) -> str:
    """``quest`` 的根依赖中对 ``dep`` 要求的步骤（未记录或没有该依赖时按 ``#end``）。"""
    for index, name in enumerate(quest.deps):
        if name == dep:
            return quest.dep_steps[index] if index < len(quest.dep_steps) else "#end"
    return "#end"


def _step_position(quest: QuestDef, step: str) -> int:
    """步骤在任务内的先后序号（按 XML 声明顺序；#end 视为最后）。

    `<id>~end` 收尾步骤与所属 `<id>` 同序（紧随其语义，但游戏精确比较时不等于 `<id>`）。
    """
    steps = list(quest.steps)
    base = step[:-4] if isinstance(step, str) and step.endswith("~end") else step
    if base in steps:
        return steps.index(base)
    if step in ("#end", "#end_dark_side"):
        return len(steps) + 1
    if step in ("", "#start"):
        return 0
    return len(steps) + 2


def current_mainline_stage(doc: SaveDoc, chain: list[QuestDef]) -> int:
    """第一个尚未「交棒」的主线任务下标；全部完成则等于链长。

    有的主线后一环依赖前一环停在某个具体步骤（如 Dragon Boots 要求 Dragon Lord
    停在 ``betray``）：此时前一环不是 ``#end``，但已经交棒，视为已推进到下一环。
    另外，若下一环已经离开 ``#start``（进行中或已完成），前一环即便停在
    ``right_choice`` 这类收尾/分支步骤，也视为已经交棒。
    """
    for index, quest in enumerate(chain):
        step = doc.values.get(f"Quest: {quest.title}")
        if _is_done(step):
            continue
        if index + 1 < len(chain):
            following = chain[index + 1]
            if step == dep_step(following, quest.title):
                continue
            next_step = doc.values.get(f"Quest: {following.title}")
            if (next_step not in (None, "", "#start")
                    and step not in (None, "", "#start")
                    and step in valid_steps(quest)):
                continue
        return index
    return len(chain)


def completed_after_gap(doc: SaveDoc, chain: list[QuestDef]) -> list[str]:
    """非连续存档中，位于首个缺口之后却已完成的任务。应用阶段预设会将它们重置。"""
    stage = current_mainline_stage(doc, chain)
    return [quest.title for quest in chain[stage + 1:]
            if _is_done(doc.values.get(f"Quest: {quest.title}"))]


def _is_done(step: Any) -> bool:
    return step in {"#end", "#end_dark_side"}


def _complete_target(quest: QuestDef, ending: str = "#end") -> str:
    """标为完成时写入的步骤；可重复任务不能写 #end（游戏会把重赛对话关掉）。"""
    ready = repeat_ready_step(quest)
    if ready:
        return ready
    return ending if ending in {"#end", "#end_dark_side"} else "#end"


def _clear_step_progress(work: dict[str, Any], title: str, line: str = "current") -> None:
    """只删除该任务自己的步骤计数键。

    不能只用 `f"Old Quest: {title} "` 做前缀：任务名可能互为前缀
    （`Dancing Lessons` 与 `Dancing Lessons II`），那样会误删下一环的键。
    """
    head = f"{schema.quest_prefix(line)}Quest: {title}"
    for key in list(work):
        if key == head:
            continue
        if not key.startswith(head + " "):
            continue
        match = schema.QUEST_PROG_RE.match(key[len(schema.quest_prefix(line)) + len("Quest: "):])
        if match and match.group("title") == title:
            del work[key]


def _put(work: dict[str, Any], key: str, value: Any) -> None:
    work[key] = value


def mainline_targets(chain: list[QuestDef], stage: int,
                     step: str | None = None, *,
                     ending: str = "#end") -> list[tuple[QuestDef, str]]:
    """阶段 ``stage`` 下每个主线任务的目标步骤。

    ``stage`` 是「当前主线任务」的下标：前面的各环按下一环的依赖要求交棒（不一定
    ``#end``，例如 Dragon Lord 停在 ``betray`` 才能让 Dragon Boots 可接取）；
    第 ``stage`` 环取选择（默认 ``#start``），再往后 ``#start``；``stage == len(chain)``
    表示全部完成，此时最后一环写 ``ending``（``#end`` 守护结局或
    ``#end_dark_side`` 黑暗结局），其余各环 ``#end``。
    """
    total = len(chain)
    stage = max(0, min(int(stage), total))
    current = chain[stage] if stage < total else None
    raw = step if isinstance(step, str) and step else "#start"
    chosen = raw if current is not None and raw in valid_steps(current) else "#start"
    final_ending = ending if ending in {"#end", "#end_dark_side"} else "#end"
    if chain and final_ending not in valid_steps(chain[-1]):
        final_ending = "#end"
    out: list[tuple[QuestDef, str]] = []
    for index, quest in enumerate(chain):
        if stage == total:
            target = final_ending if index == len(chain) - 1 else "#end"
        elif index < stage - 1:
            target = "#end"
        elif index == stage - 1:
            if chosen == "#start":
                # 下一环停在 #start 时，必须满足它对前一环的依赖步骤。
                target = dep_step(chain[stage], quest.title)
            elif (quest.title == "The Maturation of the Dragon"
                  and chain[stage].title == "The Grand Finale"):
                # 终章的分支：拒绝龙王的邀请时，Maturation 停在 right_choice；
                # 接受邀请并走暗面路线时才会直接 #end。
                if chosen in {"finale", "ask_join"}:
                    target = "waiting"
                elif chosen in {"decline", "#end"}:
                    target = "right_choice"
                else:
                    target = "#end"
            else:
                target = "#end"
        elif index == stage:
            target = chosen if chosen in valid_steps(quest) else "#start"
        else:
            target = "#start"
        out.append((quest, target))
    return out


def _gate_entries(chain: list[QuestDef], catalog: Catalog):
    """主线链上的支线门控：(主线下标, 步骤, 步骤序号, 所需支线, 该支线所需步骤)。"""
    chain_titles = {quest.title for quest in chain}
    entries = []
    for index, quest in enumerate(chain):
        for gate in quest.gates:
            if gate.quest in chain_titles or gate.quest not in catalog.quests:
                continue
            entries.append((index, gate.step, _step_position(quest, gate.step),
                            gate.quest, gate.step_required))
    return entries


def _side_dep_closure(catalog: Catalog, seeds: Iterable[str],
                      chain_titles: set[str]) -> list[str]:
    """支线依赖闭包：只沿支线的根依赖游走，不跨入主线任务。"""
    out: list[str] = []
    seen: set[str] = set()
    stack = [title for title in seeds
             if title not in chain_titles and title in catalog.quests]
    while stack:
        title = stack.pop()
        if title in seen:
            continue
        seen.add(title)
        out.append(title)
        quest = catalog.quests.get(title)
        if quest is None:
            continue
        for dep in quest.deps:
            if dep in catalog.quests and dep not in chain_titles and dep not in seen:
                stack.append(dep)
    return out


def mainline_side_sets(chain: list[QuestDef],
                       catalog: Catalog) -> tuple[list[str], list[str]]:
    """返回（必做支线, 可选支线）标题列表（已排序）。

    必做支线 = 主线任务步骤上的门控条件要求的支线 + 它们的依赖闭包。
    可选支线 = 其余「依赖闭包能追溯到主线或必做支线」的非日常支线
    （由主线解锁，但不影响主线继续推进）。
    """
    chain_titles = {quest.title for quest in chain}
    entries = _gate_entries(chain, catalog)
    mandatory = _side_dep_closure(catalog, [e[3] for e in entries], chain_titles)
    mandatory_set = set(mandatory)
    optional: list[str] = []
    for title, quest in catalog.quests.items():
        if title in chain_titles or title in mandatory_set or quest.daily or not quest.deps:
            continue
        seen: set[str] = set()
        stack = list(quest.deps)
        hit = False
        while stack:
            dep = stack.pop()
            if dep in seen:
                continue
            seen.add(dep)
            if dep in chain_titles or dep in mandatory_set:
                hit = True
                break
            dep_quest = catalog.quests.get(dep)
            if dep_quest is not None:
                stack.extend(dep_quest.deps)
        if hit:
            optional.append(title)
    return sorted(mandatory), sorted(optional)


def _expand_done(done: set[str], catalog: Catalog, chain_titles: set[str]) -> None:
    """完成的支线，其前置支线也必须是完成状态。"""
    stack = list(done)
    while stack:
        title = stack.pop()
        quest = catalog.quests.get(title)
        if quest is None:
            continue
        for dep in quest.deps:
            if dep in catalog.quests and dep not in chain_titles and dep not in done:
                done.add(dep)
                stack.append(dep)


def _can_obtain(title: str, planned: dict[str, str], catalog: Catalog,
                chain_titles: set[str], seen: frozenset[str] = frozenset()) -> bool:
    """按计划状态评估 ``title`` 是否还能接取（依赖可直接满足，或可先完成其支线前置）。"""
    if title in seen:
        return False
    quest = catalog.quests.get(title)
    if quest is None:
        return False
    for index, dep in enumerate(quest.deps):
        need = quest.dep_steps[index] if index < len(quest.dep_steps) else "#end"
        state = planned.get(dep)
        if state == need:
            continue
        if need in ("#end", "#end_dark_side") and state in ("#end", "#end_dark_side"):
            continue
        if (dep not in chain_titles and state == "#start"
                and _can_obtain(dep, planned, catalog, chain_titles, seen | {title})):
            continue
        return False
    return True


def _first_action_step(quest: QuestDef) -> str:
    """``#start`` 之后第一个可执行步骤；给需要由过场触发且已错过触发点的支线使用。"""
    for step in quest.steps:
        if step not in {"#start", "#end", "#end_dark_side"}:
            return step
    return "#start"


def _passed(dep_quest: QuestDef, state: Any, need: str) -> bool:
    """依赖任务 ``dep_quest`` 当前状态 ``state`` 是否已经过（或正好处于）``need``。"""
    if state == need:
        return True
    if need in {"#end", "#end_dark_side"} and _is_done(state):
        return True
    return _step_position(dep_quest, state) > _step_position(dep_quest, need)


def _plan_side_targets(chain: list[QuestDef], catalog: Catalog,
                       targets: list[tuple[QuestDef, str]],
                       optional_mode: str,
                       base_values: dict[str, Any]) -> dict[str, Any]:
    """根据主线目标状态，算出必做支线与可选支线的目标步骤。

    * 必做支线：主线步骤的门控条件要求的支线及其前置闭包。
      - 门控已越过：已完成（``#end``），并补齐其前置支线；
      - 正停在门控步骤：若支线仍可接取则保持 ``#start``；若因精确步骤依赖已经
        接不到，则直接写到门控要求的步骤（通常 ``#end``，如 Explosive Knowledge
        写到 ``wizard``），保证主线可以继续推进；
      - 门控还在后面：保持 ``#start``（未解锁，不提前完成）。
    * 可选支线（依赖能追溯到主线或必做支线，但不阻塞主线）：
      - ``minimal``（默认）：不改动已解锁/未受回退影响的可选支线；只有因主线
        回退而不再满足解锁条件、却又不是 ``#start`` 的可选支线才重置为 ``#start``。
      - ``keep``：完全不动任何可选支线键。
      - ``available``：``#start``；若主线已经越过其精确步骤依赖且它会由过场
        触发，则写到第一个可执行步骤，避免游戏加载后因依赖不符而无法接取；
      - ``completed``：到当前阶段已经解锁的可选支线全部完成（含可选支线
        之间的前置闭包），尚未解锁的保持 ``#start``。
    """
    chain_titles = {quest.title for quest in chain}
    target_map = {quest.title: target for quest, target in targets}
    mandatory, optional = mainline_side_sets(chain, catalog)
    optional_set = set(optional)
    entries = _gate_entries(chain, catalog)

    planned: dict[str, str] = {quest.title: target for quest, target in targets}
    for title in mandatory:
        planned[title] = "#start"
    for title in optional:
        planned[title] = "#start"

    def gate_status(entry) -> str:
        index, _step, gate_pos, _quest, _req = entry
        chain_target = target_map[chain[index].title]
        if _is_done(chain_target):
            return "passed"
        pos = _step_position(chain[index], chain_target)
        if pos > gate_pos:
            return "passed"
        return "current" if pos == gate_pos else "ahead"

    by_quest: dict[str, list[tuple]] = {}
    for entry in entries:
        by_quest.setdefault(entry[3], []).append(entry)

    done: set[str] = set()
    for title, group in by_quest.items():
        if any(gate_status(entry) == "passed" for entry in group):
            done.add(title)
    _expand_done(done, catalog, chain_titles)
    for title in done:
        planned[title] = "#end"

    forced: dict[str, str] = {}

    def gate_depth(title: str, trail: frozenset[str] = frozenset()) -> int:
        quest = catalog.quests.get(title)
        if quest is None or title in trail:
            return 0
        depths = [gate_depth(dep, trail | {title}) for dep in quest.deps
                  if dep in by_quest and dep not in done]
        return 0 if not depths else 1 + max(depths)

    pending = sorted((title for title in by_quest if title not in done),
                     key=lambda title: (gate_depth(title), title))
    for title in pending:
        if title in done:
            continue
        current = [entry for entry in by_quest[title] if gate_status(entry) == "current"]
        if not current:
            continue
        if _can_obtain(title, planned, catalog, chain_titles):
            continue
        # 被前置步骤卡住，接不到了：直接把该支线设到门控要求的步骤，让主线能继续。
        reqs = [entry[4] for entry in current]
        want = "#end" if any(req in {"#end", "#end_dark_side"} for req in reqs) else reqs[0]
        quest = catalog.quests.get(title)
        if quest is not None and want not in valid_steps(quest):
            want = "#end"
        forced[title] = want
        planned[title] = want
        for dep in _side_dep_closure(catalog, [title], chain_titles):
            if dep != title and dep not in forced:
                done.add(dep)
                planned[dep] = "#end"
        _expand_done(done, catalog, chain_titles)
        for dep in done:
            if dep not in forced:
                planned[dep] = "#end"

    mandatory_targets = {
        title: ("#end" if title in done else forced.get(title, "#start"))
        for title in mandatory
    }
    planned.update(mandatory_targets)

    def current_state(title: str) -> str:
        state = base_values.get(f"Quest: {title}", "#start")
        return "#start" if state in (None, "") else str(state)

    if optional_mode == "keep":
        optional_targets: dict[str, str] = {}
    elif optional_mode == "minimal":
        # 最小变动：按单调进度（已到达/越过所需步骤）判断哪些可选支线仍然解锁。
        # 只有因主线回退而不再可达、且当前不是 #start 的可选支线才强制回到 #start；
        # 其余可选支线的状态、计数与顺序完全保留。
        reachable: set[str] = set()
        changed = True
        while changed:
            changed = False
            for title in optional:
                if title in reachable:
                    continue
                quest = catalog.quests[title]
                ready = True
                for index, dep in enumerate(quest.deps):
                    need = quest.dep_steps[index] if index < len(quest.dep_steps) else "#end"
                    dep_quest = catalog.quests.get(dep)
                    if dep in target_map:
                        state = target_map[dep]
                    elif dep in mandatory_targets:
                        state = mandatory_targets[dep]
                    elif dep in optional_set:
                        if dep not in reachable:
                            ready = False
                            break
                        state = current_state(dep)
                    else:
                        state = current_state(dep)
                    if dep_quest is None or not _passed(dep_quest, state, need):
                        ready = False
                        break
                if ready:
                    reachable.add(title)
                    changed = True
        optional_targets = {
            title: "#start" for title in optional
            if title not in reachable and current_state(title) != "#start"
        }
    elif optional_mode == "completed":
        done_optional: set[str] = set()
        changed = True
        while changed:
            changed = False
            for title in optional:
                if title in done_optional:
                    continue
                quest = catalog.quests[title]
                ready = True
                for index, dep in enumerate(quest.deps):
                    need = quest.dep_steps[index] if index < len(quest.dep_steps) else "#end"
                    if dep in target_map:
                        dep_quest = catalog.quests.get(dep)
                        if dep_quest is None or not _passed(dep_quest, target_map[dep], need):
                            ready = False
                            break
                    elif dep in mandatory_targets:
                        dep_quest = catalog.quests.get(dep)
                        if dep_quest is None or not _passed(dep_quest, mandatory_targets[dep], need):
                            ready = False
                            break
                    elif dep in optional:
                        if dep not in done_optional:
                            ready = False
                            break
                    else:
                        ready = False
                        break
                if ready:
                    done_optional.add(title)
                    changed = True
        optional_targets = {
            title: (_complete_target(catalog.quests[title])
                    if title in done_optional else "#start")
            for title in optional
        }
    else:
        optional_targets = {}
        for title in optional:
            quest = catalog.quests[title]
            missed = False
            for index, dep in enumerate(quest.deps):
                if dep not in target_map:
                    continue
                need = quest.dep_steps[index] if index < len(quest.dep_steps) else "#end"
                state = target_map[dep]
                if state == need:
                    continue
                dep_quest = catalog.quests.get(dep)
                if dep_quest is not None and _passed(dep_quest, state, need):
                    missed = True
                    break
            optional_targets[title] = _first_action_step(quest) if missed else "#start"

    return {
        "targets": {**mandatory_targets, **optional_targets},
        "mandatory": mandatory_targets,
        "optional": optional_targets,
    }


def build_mainline_plan(doc: SaveDoc, chain: list[QuestDef], stage: int,
                        step: str | None = None, *, catalog: Catalog | None = None,
                        sync_recipes: bool = False,
                        optional_mode: str = "minimal",
                        ending: str = "#end") -> QuestPlan:
    """调主线到阶段 ``stage``；必做支线随阶段联动，可选支线按 ``optional_mode`` 设置。

    ``stage == len(chain)`` 时，``ending`` 选择最后一环的终局：
    ``#end``（守护结局）或 ``#end_dark_side``（黑暗结局）。
    """
    if not chain:
        raise ValueError("mainline unavailable")
    if optional_mode not in {"minimal", "available", "completed", "keep"}:
        raise ValueError(f"unknown optional_mode: {optional_mode}")
    if ending not in {"#end", "#end_dark_side"}:
        raise ValueError(f"unknown ending: {ending}")
    stage = max(0, min(int(stage), len(chain)))
    targets = mainline_targets(chain, stage, step, ending=ending)
    work = dict(doc.values)
    for quest, target in targets:
        _clear_step_progress(work, quest.title)
        _put(work, f"Quest: {quest.title}", target)

    metrics: dict[str, Any] = {
        "stage": stage, "total": len(chain),
        "current": chain[stage].title if stage < len(chain) else "",
        "step": step or ("#end" if stage == len(chain) else "#start"),
        "ending": ending if stage == len(chain) else "",
        "recipes_changed": 0, "side_mandatory": {}, "side_optional": {},
    }
    if catalog:
        side = _plan_side_targets(chain, catalog, targets, optional_mode, work)
        metrics["side_mandatory"] = side["mandatory"]
        metrics["side_optional"] = side["optional"]
        for title, target in side["targets"].items():
            _clear_step_progress(work, title)
            if target == "#start":
                work.pop(f"Quest Complete: {title}", None)
                work.pop(f"Daily: {title}", None)
            _put(work, f"Quest: {title}", target)
    if sync_recipes:
        metrics["recipes_changed"] = _sync_mainline_recipes(work, chain, catalog)
    return _make_plan(doc, work, "mainline", metrics)


# --------------------------------------------------------------------------- #
# Sky Whisp（14.6 Skyblock 专属线性任务线）
# --------------------------------------------------------------------------- #

def skyblock_chain(catalog: Catalog) -> list[QuestDef]:
    """按依赖顺序返回 Sky Whisp 任务；14.6 为 33 环单链。"""
    defs = catalog.skyblock_quests
    if not defs:
        return []
    children: dict[str, list[str]] = {title: [] for title in defs}
    roots: list[str] = []
    for title, quest in defs.items():
        linked = [dep for dep in quest.deps if dep in defs]
        if linked:
            for dep in linked:
                children[dep].append(title)
        else:
            roots.append(title)
    if len(roots) != 1:
        return []
    chain: list[QuestDef] = []
    seen: set[str] = set()
    node = roots[0]
    while node and node not in seen:
        seen.add(node)
        chain.append(defs[node])
        kids = children.get(node, [])
        node = kids[0] if len(kids) == 1 else ""
    return chain if len(chain) == len(defs) else []


def skyblock_steps(quest: QuestDef) -> list[str]:
    """Sky Whisp 可选步骤：#start、XML 步骤（含 `~end`）与 #end，不含暗面结局。"""
    steps = _with_finish_steps(quest)
    if "#end" not in steps:
        steps.append("#end")
    return steps


def is_biome_step(quest: QuestDef, step: str | None) -> bool:
    """该步骤是否由 `<biomestep>` / `<biome>` 目标驱动（进度在世界存档的群系数据里）。"""
    if not isinstance(step, str) or not step:
        return False
    base = step[:-4] if step.endswith("~end") else step
    return base in getattr(quest, "biome_steps", ())


def skyblock_targets(chain: list[QuestDef], stage: int,
                     step: str | None = None) -> list[tuple[QuestDef, str]]:
    """``stage`` = 已完成的前置 Sky Whisp 任务数；当前任务选 ``step``。"""
    total = len(chain)
    stage = max(0, min(int(stage), total))
    current = chain[stage] if stage < total else None
    raw = step if isinstance(step, str) and step else "#start"
    chosen = raw if current is not None and raw in skyblock_steps(current) else "#start"
    out: list[tuple[QuestDef, str]] = []
    for index, quest in enumerate(chain):
        if stage == total or index < stage:
            target = "#end"
        elif index == stage:
            target = chosen
        else:
            target = "#start"
        out.append((quest, target))
    return out


def current_skyblock_stage(doc: SaveDoc, chain: list[QuestDef]) -> int:
    """第一个尚未完成的 Sky Whisp 任务下标；全部完成等于链长。"""
    for index, quest in enumerate(chain):
        if not _is_done(doc.values.get(f"Quest: {quest.title}", "#start")):
            return index
    return len(chain)


def skyblock_completed_after_gap(doc: SaveDoc, chain: list[QuestDef]) -> list[str]:
    """首个未完成 Sky Whisp 任务之后却已结束的任务（非连续进度）。"""
    stage = current_skyblock_stage(doc, chain)
    return [quest.title for quest in chain[stage + 1:]
            if _is_done(doc.values.get(f"Quest: {quest.title}", "#start"))]


def build_skyblock_plan(doc: SaveDoc, chain: list[QuestDef], stage: int,
                        step: str | None = None, *,
                        catalog: Catalog | None = None,
                        sync_recipes: bool = False) -> QuestPlan:
    """把 Sky Whisp 任务线设到第 ``stage`` 个任务；前置全部 #end，后续 #start。"""
    if not chain:
        raise ValueError("skyblock chain unavailable")
    stage = max(0, min(int(stage), len(chain)))
    targets = skyblock_targets(chain, stage, step)
    work = dict(doc.values)
    for quest, target in targets:
        _clear_step_progress(work, quest.title)
        if target == "#start":
            work.pop(f"Quest Complete: {quest.title}", None)
            work.pop(f"Daily: {quest.title}", None)
        _put(work, f"Quest: {quest.title}", target)
    metrics: dict[str, Any] = {
        "stage": stage, "total": len(chain),
        "current": chain[stage].title if stage < len(chain) else "",
        "step": step or ("#end" if stage == len(chain) else "#start"),
        "recipes_changed": 0,
    }
    if sync_recipes:
        metrics["recipes_changed"] = _sync_mainline_recipes(work, chain, catalog)
    return _make_plan(doc, work, "skyblock", metrics)


def _recipe_keys(recipe: str) -> list[str]:
    """配方的全部键名：当前名 + 历史别名（14.5.5 合并过 Sunshard）。"""
    return [f"Recipe: {name}" for name in schema.recipe_names(recipe)]


def _recipe_still_provided(work: dict[str, Any], recipe: str, catalog: Catalog) -> bool:
    """同名配方可能由当前或旧任务线的多个任务提供，任一已完成来源都存在就保留。

    判断要按别名组进行：旧存档写的是 `Sunshard Wizard`，新目录写的是 `Sunshard`，
    两者是同一个配方，不能因为名字不同就当成"没有来源"而误删。
    """
    names = set(schema.recipe_names(recipe))
    for title, recipes in catalog.quest_recipes.items():
        if not names.intersection(recipes):
            continue
        if _is_done(work.get(f"Quest: {title}")) or _is_done(work.get(f"Old Quest: {title}")):
            return True
    return False


def _sync_mainline_recipes(work: dict[str, Any], chain: list[QuestDef],
                           catalog: Catalog | None) -> int:
    if catalog is None:
        catalog = Catalog(quests={q.title: q for q in chain},
                          quest_recipes={q.title: q.recipes for q in chain if q.recipes})
    before = dict(work)
    for quest in chain:
        for recipe in quest.recipes:
            keys = _recipe_keys(recipe)
            if _is_done(work.get(f"Quest: {quest.title}")):
                # 只补当前名，不伪造历史别名键。
                work[keys[0]] = 1
            elif not _recipe_still_provided(work, recipe, catalog):
                for key in keys:
                    work.pop(key, None)
    return sum(before.get(key) != work.get(key) or (key in before) != (key in work)
               for key in set(before) | set(work))


def _with_finish_steps(quest: QuestDef) -> list[str]:
    """XML 声明的步骤 + 运行时生成的 `<id>~end` 收尾步骤，保持声明顺序。

    动作型步骤（killstep/collectstep/…）在游戏里会被拆成两个步骤，存档里两个 id
    都可能出现；只列 XML 的 id 会让收尾状态既无法显示也无法写回。
    """
    finish = set(getattr(quest, "finish_steps", ()))
    out: list[str] = []
    for step in dict.fromkeys(quest.steps):
        out.append(step)
        if step in finish:
            out.append(f"{step}~end")
    return out


def valid_steps(quest: QuestDef) -> list[str]:
    steps = _with_finish_steps(quest)
    for end in ("#end", "#end_dark_side"):
        if end not in steps:
            steps.append(end)
    return steps


def is_done(value: Any) -> bool:
    """对外暴露的完成判定：供页面做前置检查。"""
    return _is_done(value)


def audit_quests(values: dict[str, Any], catalog: Catalog | None) -> list[QuestAnomaly]:
    """检查会让正常游戏推进受阻的任务状态（只针对当前任务线）。"""
    if catalog is None or getattr(catalog, "error", ""):
        return []
    if schema.quest_line(values.get(schema.QUEST_LINE_KEY, 0)) != "current":
        return []
    states = {title: values.get(f"Quest: {title}", "#start")
              for title in catalog.quests}
    out: list[QuestAnomaly] = []

    # 1. 可重复任务被写成 #end / #end_dark_side：游戏不再提供重赛对话。
    for title, quest in catalog.quests.items():
        ready = repeat_ready_step(quest)
        if not ready:
            continue
        state = states[title]
        if _is_done(state):
            out.append(QuestAnomaly(
                "W_QUEST_REPEAT_CLOSED", f"Quest: {title}",
                {"title": title, "npc": quest.npc, "step": ready, "actual": str(state)}))

    chain = mainline(catalog)
    if not chain:
        return out
    chain_titles = {quest.title for quest in chain}

    # 2. 下一环停在 #start，但前一环已经越过它要求的精确步骤：游戏不再提供下一环。
    for prev, following in zip(chain, chain[1:]):
        next_state = states.get(following.title, "#start")
        if next_state not in (None, "", "#start"):
            continue
        need = dep_step(following, prev.title)
        actual = states.get(prev.title, "#start")
        if actual == need:
            continue
        if need in {"#end", "#end_dark_side"}:
            # 前一环仍在进行中时可以继续走到 #end；只有停在另一种结局才无法再推进。
            blocked = actual in {"#end", "#end_dark_side"}
        else:
            # 依赖要求前一环停在一个具体步骤：已结束或已经越过该步骤都再也接不到下一环。
            blocked = (actual in {"#end", "#end_dark_side"}
                       or _step_position(prev, actual) >= _step_position(prev, need))
        if blocked:
            out.append(QuestAnomaly(
                "W_MAINLINE_DEP", f"Quest: {following.title}",
                {"title": following.title, "prev": prev.title,
                 "need": need, "actual": str(actual)}))

    # 3. 主线正停在门控步骤，但所需支线已越过要求步骤或再也接不到。
    groups: dict[tuple[int, str, str], set[str]] = {}
    for index, step_id, _pos, side_title, required in _gate_entries(chain, catalog):
        groups.setdefault((index, step_id, side_title), set()).add(required)
    for (index, step_id, side_title), requirements in groups.items():
        chain_quest = chain[index]
        chain_state = states.get(chain_quest.title, "#start")
        if chain_state != step_id:
            continue
        side_quest = catalog.quests.get(side_title)
        if side_quest is None:
            continue
        side_state = states.get(side_title, "#start")
        if side_state in requirements:
            continue
        pos = _step_position(side_quest, side_state)
        can_reach = any(_step_position(side_quest, req) > pos for req in requirements)
        blocked = not can_reach
        if can_reach and side_state in (None, "", "#start"):
            blocked = not _can_obtain(side_title, states, catalog, chain_titles)
        if blocked:
            out.append(QuestAnomaly(
                "W_QUEST_GATE_BLOCKED", f"Quest: {chain_quest.title}",
                {"chain": chain_quest.title, "step": step_id, "quest": side_title,
                 "need": "/".join(sorted(requirements)), "actual": str(side_state)}))
    return out


def build_side_plan(doc: SaveDoc, quest: QuestDef, action: str,
                    ending: str = "#end") -> QuestPlan:
    if action not in {"complete", "reset"}:
        raise ValueError(action)
    line = quest.line
    work = dict(doc.values)
    key = schema.quest_key(line, "quest", quest.title)
    _clear_step_progress(work, quest.title, line)
    if action == "complete":
        _put(work, key, _complete_target(quest, ending))
    else:
        _put(work, key, "#start")
        work.pop(schema.quest_key(line, "complete", quest.title), None)
        work.pop(schema.quest_key(line, "daily", quest.title), None)
    return _make_plan(doc, work, f"side:{action}", {"title": quest.title, "action": action,
                                                    "line": line})


def daily_slider_upper(current: int, tiers: tuple[int, ...]) -> int:
    """当前值上方始终留出至少 5 次，阈值上方也保留可继续调整的空间。"""
    return max(10, int(current) + 5, (max(tiers) if tiers else 0) + 5)


def build_daily_plan(doc: SaveDoc, quest: QuestDef, count: int,
                     state: str = "keep") -> QuestPlan:
    if state not in {"keep", "completed", "reset"}:
        raise ValueError(state)
    work = dict(doc.values)
    _put(work, f"Quest Complete: {quest.title}", max(0, int(count)))
    if state != "keep":
        _clear_step_progress(work, quest.title)
        _put(work, f"Quest: {quest.title}", "#end" if state == "completed" else "#start")
    if state == "reset":
        work.pop(f"Daily: {quest.title}", None)
    return _make_plan(doc, work, "daily", {
        "title": quest.title, "count": max(0, int(count)), "state": state,
    })


def _make_plan(doc: SaveDoc, work: dict[str, Any], op: str,
               metrics: dict[str, Any]) -> QuestPlan:
    order = [key for key in doc.order if key in work]
    seen = set(order)
    order.extend(key for key in work if key not in seen)
    changes: list[Change] = []
    for key, value in work.items():
        if key not in doc.values:
            changes.append(Change("add", key, None, value))
        elif kind_of(doc.values[key]) != kind_of(value) or doc.values[key] != value:
            changes.append(Change("modify", key, doc.values[key], value))
    for key, value in doc.values.items():
        if key not in work:
            changes.append(Change("remove", key, value, None))
    return QuestPlan(op=op, values=work, order=order, changes=changes, metrics=metrics)


def apply_plan(doc: SaveDoc, plan: QuestPlan) -> None:
    doc.push_undo(f"quest:{plan.op}")
    doc.values = dict(plan.values)
    doc.reorder([key for key in plan.order if key in doc.values])


# --------------------------------------------------------------------------- #
# 任务线：当前 / 旧
# --------------------------------------------------------------------------- #

def active_questline(doc: SaveDoc) -> str:
    return schema.quest_line(doc.get(schema.QUEST_LINE_KEY, 0))


def line_stats(doc: SaveDoc, line: str) -> dict[str, int]:
    rows = [row for row in doc.quests() if row["line"] == line]
    done = sum(1 for row in rows if _is_done(row["step"]))
    start = sum(1 for row in rows if row["step"] in {"#start", ""})
    return {"total": len(rows), "done": done,
            "active": len(rows) - done - start, "start": start}


def line_key_counts(doc: SaveDoc) -> dict[str, int]:
    """两套键族各自有多少键；用于切换任务线前的确认信息。"""
    current = ("Quest: ", "Quest Complete: ", "Daily: ", "Recipe: ")
    old = ("Old Quest: ", "Old Quest Complete: ", "Old Daily: ", "Old Recipe: ")
    counts = {"current": 0, "old": 0}
    for key in doc.order:
        if key.startswith(old):
            counts["old"] += 1
        elif key.startswith(current):
            counts["current"] += 1
    return counts


def editable_steps(quest: QuestDef) -> list[str]:
    """可写步骤：#start、XML 声明的步骤（含 `<id>~end`）与 #end。旧线不提供暗面结局。"""
    steps = _with_finish_steps(quest)
    if "#end" not in steps:
        steps.append("#end")
    if quest.line != "old" and "#end_dark_side" not in steps:
        steps.append("#end_dark_side")
    return steps


def step_targets(quest: QuestDef, step: str) -> list[tuple[str, int]]:
    """某步骤的目标摘要，只读展示用：[(目标名, 数量)]。收尾步骤沿用所属步骤的目标。"""
    base = step.split("~", 1)[0]
    return [(target.target, target.count) for target in quest.targets
            if target.step == base]


@dataclass
class QuestForest:
    defs: dict[str, QuestDef]
    roots: list[str]
    children: dict[str, list[str]]
    parent: dict[str, str]
    depth: dict[str, int]
    order: list[str]

    def path_to(self, title: str) -> list[str]:
        chain: list[str] = []
        seen: set[str] = set()
        node = title
        while node and node not in seen:
            seen.add(node)
            chain.append(node)
            node = self.parent.get(node, "")
        chain.reverse()
        return chain

    def subtree(self, title: str) -> list[str]:
        out: list[str] = []
        stack = [title]
        while stack:
            node = stack.pop()
            out.append(node)
            stack.extend(reversed(self.children.get(node, [])))
        return out


def old_forest(catalog: Catalog) -> QuestForest:
    """旧任务线是单亲森林：4 个根、严格树形。商店任务不参与。"""
    defs = {title: quest for title, quest in catalog.old_quests.items() if not quest.shop}
    children: dict[str, list[str]] = {title: [] for title in defs}
    parent: dict[str, str] = {}
    roots: list[str] = []
    for title, quest in defs.items():
        linked = [dep for dep in quest.deps if dep in defs]
        if linked:
            parent[title] = linked[0]
            children[linked[0]].append(title)
        else:
            roots.append(title)
    for kids in children.values():
        kids.sort(key=lambda t: (defs[t].source_order, t))
    roots.sort(key=lambda t: (defs[t].source_order, t))

    depth: dict[str, int] = {}
    order: list[str] = []

    def walk(title: str, level: int) -> None:
        depth[title] = level
        order.append(title)
        for child in children[title]:
            walk(child, level + 1)

    for root in roots:
        walk(root, 0)
    for title in sorted(defs, key=lambda t: (defs[t].source_order, t)):
        if title not in depth:      # 依赖成环等异常数据：当作根，避免丢节点
            walk(title, 0)
    return QuestForest(defs, roots, children, parent, depth, order)


def build_quest_plan(doc: SaveDoc, quest: QuestDef, step: str) -> QuestPlan:
    if step not in editable_steps(quest):
        raise ValueError(f"invalid step: {step}")
    ready = repeat_ready_step(quest)
    if ready and _is_done(step):
        step = ready
    work = dict(doc.values)
    _clear_step_progress(work, quest.title, quest.line)
    work[schema.quest_key(quest.line, "quest", quest.title)] = step
    return _make_plan(doc, work, "quest", {"title": quest.title, "step": step,
                                           "line": quest.line})


def build_chain_plan(doc: SaveDoc, forest: QuestForest, node: str,
                     mode: str) -> QuestPlan:
    if mode not in {"complete", "reset"}:
        raise ValueError(mode)
    if node not in forest.defs:
        raise ValueError(f"unknown quest: {node}")
    titles = forest.path_to(node) if mode == "complete" else forest.subtree(node)
    work = dict(doc.values)
    for title in titles:
        _clear_step_progress(work, title, "old")
        if mode == "complete":
            work[schema.quest_key("old", "quest", title)] = "#end"
        else:
            work[schema.quest_key("old", "quest", title)] = "#start"
            work.pop(schema.quest_key("old", "complete", title), None)
            work.pop(schema.quest_key("old", "daily", title), None)
    return _make_plan(doc, work, f"chain:{mode}",
                      {"node": node, "mode": mode, "quests": titles})


def build_questline_plan(doc: SaveDoc, line: str) -> QuestPlan:
    """切换任务线只写 Questline 一个键；切回当前线时，缺失键等价 0，不必补写。"""
    work = dict(doc.values)
    if line == "old":
        work[schema.QUEST_LINE_KEY] = 1
    elif schema.QUEST_LINE_KEY in work:
        work[schema.QUEST_LINE_KEY] = 0
    return _make_plan(doc, work, "questline", {"line": line})
