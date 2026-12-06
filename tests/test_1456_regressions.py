"""14.5.6 回归：宠物复活时间键、每日登录补齐键、宠物重置。

14.5.6 的 PetExperience.SetReviveTime 用 CharPrefs.SetString 写入
`<预制体名>(Clone) ReviveAt`，值是 DateTime.ToString("o") 的 ISO 8601 文本；
宠物复活时 DeleteKey 删掉。编辑器曾把未登记的宠物属性一律当 float，
于是这个键被判成 E_TYPE 并阻断保存。

全部在临时目录的合成存档上运行，不读取也不写入真实存档。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bsjson  # noqa: E402
import model  # noqa: E402
import reset as reset_mod  # noqa: E402
import schema  # noqa: E402
import storage  # noqa: E402
import validate  # noqa: E402

_failures: list[str] = []

REVIVE_KEY = "Drako(Clone) ReviveAt"
# 游戏侧 DateTime.ToString("o")，七位小数 + 时区偏移
REVIVE_VALUE = "2026-12-02T08:00:00.0000000+08:00"


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        _failures.append(name)


def _pet_values(**extra) -> dict:
    base = {
        "charName": "Demo",
        "DrakoUnlocked": 16,
        "Drako(Clone) Current Level": 20,
        "Drako(Clone) Current Experience": 1200,
        "Drako(Clone) MaxHealth": 400.0,
        "Drako(Clone) CurHealth": 0.0,
        "Drako(Clone) Hunger": 30.0,
        "Drako(Clone) LastRegen": 0.0,
        "Drako(Clone) ReviveAt": REVIVE_VALUE,
        "Quest: A New Beginning": "#end",
        "Achieve: World Breaker daily caught up": 1,
        "Achieve: World Breaker daily": 7,
    }
    base.update(extra)
    return base


def _write_save(folder: Path, name: str, values: dict) -> Path:
    path = folder / f"{name}.chr"
    path.write_text(json.dumps(values, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def test_revive_key_spec() -> None:
    pets = schema.detect_pets(_pet_values().keys())
    check("能从存档推断出宠物名", pets == {"Drako"}, str(pets))

    spec = schema.spec_for(REVIVE_KEY, pets)
    check("复活时间键有规格", spec is not None)
    check("类型为字符串", spec is not None and spec.kind == "str",
          spec.kind if spec else "")
    check("归入宠物属性", schema.classify(REVIVE_KEY, pets) == "pet_stat")
    check("kind_for 返回 str", schema.kind_for(REVIVE_KEY, pets) == "str")
    check("标签可读", spec is not None and spec.label_zh == "复活时间",
          spec.label_zh if spec else "")

    # 其余宠物属性仍按原类型，不应被这次登记带偏。
    check("CurHealth 仍是 float", schema.kind_for("Drako(Clone) CurHealth", pets) == "float")
    check("Current Level 仍是 int", schema.kind_for("Drako(Clone) Current Level", pets) == "int")


def test_revive_key_validates() -> None:
    with tempfile.TemporaryDirectory() as raw:
        path = _write_save(Path(raw), "Reviving", _pet_values())
        doc = storage.read_save(path)
        check("读回的值是字符串", isinstance(doc.get(REVIVE_KEY), str),
              type(doc.get(REVIVE_KEY)).__name__)

        issues = validate.validate(doc)
        check("不报类型错误",
              not any(i.code == "E_TYPE" for i in issues),
              str([(i.code, i.key, i.params) for i in issues if i.code == "E_TYPE"]))
        check("不报未知键", not any(i.code == "W_UNKNOWN" for i in issues),
              str([(i.code, i.key) for i in issues if i.code == "W_UNKNOWN"]))
        check("没有 ERROR 级问题",
              not any(i.level == validate.ERROR for i in issues),
              str([(i.code, i.key) for i in issues if i.level == validate.ERROR]))

        # 存回去再读，格式不应被改动（存档是游戏自己的紧凑写法，用 bsjson 解析）。
        again = model.SaveDoc.from_dict(dict(bsjson.loads(doc.serialize()).entries))
        check("序列化后值不变", again.get(REVIVE_KEY) == REVIVE_VALUE,
              repr(again.get(REVIVE_KEY)))


def test_float_value_still_rejected() -> None:
    """反向确认：这个键的规格确实在起作用，写成浮点仍应由校验拦住。"""
    doc = model.SaveDoc.from_dict({"charName": "Demo", "Drako(Clone) ReviveAt": 0.0})
    issues = validate.validate(doc)
    check("浮点值被判定为类型错误",
          any(i.code == "E_TYPE" and i.key == REVIVE_KEY for i in issues),
          str([(i.code, i.key) for i in issues]))


def test_daily_caught_up_key() -> None:
    key = "Achieve: World Breaker daily caught up"
    check("每日登录补齐键有规格", schema.spec_for(key) is not None)
    check("类型为 int", schema.kind_for(key) == "int", str(schema.kind_for(key)))
    check("归入成就", schema.classify(key) == "achieve")

    doc = model.SaveDoc.from_dict({"charName": "Demo", key: 1})
    issues = validate.validate(doc)
    check("补齐键不报未知", not any(i.code == "W_UNKNOWN" for i in issues),
          str([(i.code, i.key) for i in issues]))


def test_pet_reset_drops_revive() -> None:
    with tempfile.TemporaryDirectory() as raw:
        path = _write_save(Path(raw), "Reviving", _pet_values())
        doc = storage.read_save(path)

        plan = reset_mod.build_plan(doc, reset_mod.OP_PETS)
        removed = {c.key for c in plan.changes if c.kind == "remove"}
        check("计划里包含复活时间键", REVIVE_KEY in removed, str(sorted(removed)))
        check("计划里包含宠物生命键", "Drako(Clone) CurHealth" in removed)

        reset_mod.apply_plan(doc, plan)
        check("重置后复活时间被删除", doc.get(REVIVE_KEY) is None,
              repr(doc.get(REVIVE_KEY)))
        check("重置后不再残留任何宠物属性键",
              not any(schema.PET_STAT_RE.match(k) for k in doc.values))
        check("宠物档案键保留", doc.get("DrakoUnlocked") == 16,
              repr(doc.get("DrakoUnlocked")))

        issues = validate.validate(doc)
        check("重置后无 ERROR",
              not any(i.level == validate.ERROR for i in issues),
              str([(i.code, i.key) for i in issues if i.level == validate.ERROR]))


def main() -> int:
    for title, fn in (("复活时间键规格", test_revive_key_spec),
                      ("复活时间键校验", test_revive_key_validates),
                      ("类型错误仍被拦截", test_float_value_still_rejected),
                      ("每日登录补齐键", test_daily_caught_up_key),
                      ("宠物重置清理", test_pet_reset_drops_revive)):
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
