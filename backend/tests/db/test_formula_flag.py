"""M6：builder 必须如实标出「检索到了东西但没有落到结构化经方」。"""

from app.db.models import Case, Formula
from app.rag import builders
from app.rag.gate import DISCLAIMER
from app.search.query import MATCH_EXACT, Hit


def _case_hit(case_id: int, score: float = 0.62) -> Hit:
    return Hit("case", case_id, "问99", "问99｜小腿肿痛", score, "vector",
               "06-医案/临床问答对.md#问99")


def _formula_hit(formula_id: int) -> Hit:
    return Hit("formula", formula_id, "桂枝汤", "", 1.0, MATCH_EXACT, "")


def _case(session, formula_ids: list[int]) -> Case:
    case = Case(no="问99", category="测试", chief_complaint="小腿肿痛",
                pathogenesis="测试", treatment="测试", tips=None,
                treatment_formula_ids=formula_ids, added_herbs=[])
    session.add(case)
    session.flush()
    return case


def _formula(session, name: str = "桂枝汤") -> Formula:
    formula = Formula(canonical_name=name, anchor="candidate")
    session.add(formula)
    session.flush()
    return formula


def test_syndrome_without_formula_is_marked_unresolved(db_session):
    case = _case(db_session, [])
    ans = builders.build_syndrome(db_session, "常年喝牛奶 小腿肿痛",
                                  [_case_hit(case.id)], [_case_hit(case.id)])
    assert ans.formula_resolved is False
    assert ans.sections[0].title == builders.RELATED_TITLE
    assert ans.sections[1].lines == builders.NO_FORMULA_LINES


def test_syndrome_with_case_formula_is_resolved(db_session):
    formula = _formula(db_session)
    case = _case(db_session, [formula.id])
    ans = builders.build_syndrome(db_session, "咳嗽气喘痰白不能平躺",
                                  [_case_hit(case.id)], [_case_hit(case.id)])
    assert ans.formula_resolved is True
    assert ans.sections[0].title == "辨证"
    assert ans.sections[1].lines[0].startswith("治：")


def test_syndrome_with_exact_formula_hit_is_resolved(db_session):
    formula = _formula(db_session, "麻黄汤")
    # case_hit 分数低于 0.30 时不采信医案，只认整名精确的方剂 hit
    low_case = Hit("case", 999, "问999", "", 0.2, "vector", "")
    ans = builders.build_syndrome(db_session, "麻黄汤", [_formula_hit(formula.id)], [low_case])
    assert ans.formula_resolved is True
    assert ans.sections[0].title == "辨证"
    assert ans.sections[1].lines[0].startswith("治：") and "麻黄汤" in ans.sections[1].lines[0]


def test_entity_intents_are_not_applicable(db_session):
    formula = _formula(db_session, "甘草汤")
    assert builders.build_formula(db_session, formula.id).formula_resolved is None
    assert builders.build_followup("我不舒服") == builders.DEFAULT_FOLLOWUP


def test_composite_resolution_follows_formula_mention(db_session):
    formula = _formula(db_session, "桂枝汤")
    case = _case(db_session, [])
    hits, case_hits = [_case_hit(case.id)], [_case_hit(case.id)]

    unresolved = builders.build_composite(db_session, "小腿肿痛配合风池穴", hits, case_hits,
                                          found={})
    assert unresolved.formula_resolved is False
    assert unresolved.sections[0].title == builders.RELATED_TITLE

    resolved = builders.build_composite(db_session, "桂枝汤配合风池穴", hits, case_hits,
                                        found={"formula": (formula.id, "桂枝汤")})
    assert resolved.formula_resolved is True
    assert resolved.sections[0].title == "辨证"
