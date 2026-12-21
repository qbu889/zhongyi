from sqlalchemy import func, select

from app.db.models import (
    Acupoint,
    AcupointSymptom,
    Case,
    Formula,
    FormulaAlias,
    FormulaComponent,
    FormulaDoseVariant,
    FormulaEvidence,
    FormulaItem,
    FormulaVariantPair,
    FrameworkChunk,
    Herb,
    PendingFormulaName,
)
from app.etl import loaders
from app.etl.corpus import rel_key


def _load(session, corpus):
    loaders.load_corpus(session, corpus)


def test_silent_skips_are_declared_in_the_summary(db_session, corpus):
    """任何「跳过」都必须出现在 summary.skipped 里——FR-13 的完整性依赖它。
    数字来自真实语料整库入库实测：verify 产出 81 对，可落库 77 对。"""
    summary = loaders.load_corpus(db_session, corpus)
    assert summary.counts["pair"] == 77
    assert summary.skipped.get("pair_missing_variant") == 4
    assert summary.noise_tokens == 34, "解析噪声被剔除且已计数"
    assert summary.dangling_herb_items == 449, "herb_id 悬空数（FR-13 ⑤ 的规模）"
    assert summary.counts["formula"] == 423
    assert summary.counts["evidence"] == 610
    assert summary.counts["component"] == 28       # 14 合方 × 2 成分边
    assert summary.counts["pending"] == 64   # 含合方无组成 3 / 一行多方 3 / 有名无组成 1


def test_second_load_is_idempotent(db_session, corpus):
    _load(db_session, corpus)
    first = {
        "herb": db_session.scalar(select(func.count()).select_from(Herb)),
        "formula": db_session.scalar(select(func.count()).select_from(Formula)),
        "variant": db_session.scalar(select(func.count()).select_from(FormulaDoseVariant)),
        "item": db_session.scalar(select(func.count()).select_from(FormulaItem)),
        "evidence": db_session.scalar(select(func.count()).select_from(FormulaEvidence)),
        "pair": db_session.scalar(select(func.count()).select_from(FormulaVariantPair)),
        "alias": db_session.scalar(select(func.count()).select_from(FormulaAlias)),
        "component": db_session.scalar(select(func.count()).select_from(FormulaComponent)),
        "pending": db_session.scalar(select(func.count()).select_from(PendingFormulaName)),
        "case": db_session.scalar(select(func.count()).select_from(Case)),
        "acupoint": db_session.scalar(select(func.count()).select_from(Acupoint)),
        "acupoint_symptom": db_session.scalar(select(func.count()).select_from(AcupointSymptom)),
        "framework_chunk": db_session.scalar(select(func.count()).select_from(FrameworkChunk)),
    }
    assert first["herb"] == 379
    assert first["case"] == 30
    assert first["item"] > 2000
    assert first["acupoint"] == 346          # 11 个奇穴 meridian 存 ''，不得重复插入

    _load(db_session, corpus)          # 再来一遍，模拟重复 reindex
    second = {k: db_session.scalar(select(func.count()).select_from(t))
              for k, t in [("herb", Herb), ("formula", Formula), ("variant", FormulaDoseVariant),
                           ("item", FormulaItem), ("evidence", FormulaEvidence),
                           ("pair", FormulaVariantPair), ("alias", FormulaAlias),
                           ("component", FormulaComponent), ("pending", PendingFormulaName),
                           ("case", Case), ("acupoint", Acupoint),
                           ("acupoint_symptom", AcupointSymptom),
                           ("framework_chunk", FrameworkChunk)]}
    assert second == first, "重复入库不得改变任何表行数（幂等）"


def test_pending_decision_is_not_overwritten_by_reindex(db_session, corpus):
    """候选队列里的人工判定是资产：重跑 ETL 只准刷新置信度，不准改 decision。"""
    _load(db_session, corpus)
    row = db_session.scalar(select(PendingFormulaName).limit(1))
    assert row is not None
    row.decision = "confirmed_new"
    row.decided_by = "linziwang"
    db_session.flush()

    _load(db_session, corpus)
    # `expire_all` 是这条断言成立的前提，不是修饰：`session.get()` 命中身份图时直接返回
    # 内存里那个对象、根本不查库，所以少了这一行，哪怕第二次 load 真把 decision 抹回
    # pending，断言照样绿（就是 R-M5-7 的失效模式）。实测证据：给 pending 的 DO UPDATE
    # 集合加上 `decision` 后，只有 expire 过的版本会翻红。
    db_session.expire_all()
    after = db_session.get(PendingFormulaName, row.id)
    assert after.decision == "confirmed_new" and after.decided_by == "linziwang"


def test_confirmed_formula_status_is_never_downgraded(db_session, corpus):
    _load(db_session, corpus)
    guizhi = db_session.scalar(select(Formula).where(Formula.canonical_name == "桂枝汤"))
    guizhi.status = "confirmed"
    db_session.flush()

    _load(db_session, corpus)
    assert db_session.get(Formula, guizhi.id).status == "confirmed"


def test_unresolved_herb_text_is_kept_and_queryable(db_session, corpus):
    """FR-13 ⑤：herb_id 为空的行必须能枚举出来，不能静默丢药味。"""
    _load(db_session, corpus)
    dangling = db_session.scalars(select(FormulaItem).where(FormulaItem.herb_id.is_(None))).all()
    assert dangling
    assert {d.herb_text for d in dangling} & {"生姜", "黄芪", "党参"}
    # 关联上的那部分要真能 join 到 herb
    linked = db_session.scalar(
        select(func.count()).select_from(FormulaItem).where(FormulaItem.herb_id.isnot(None)))
    assert linked > 1500


def test_symptom_labels_do_not_create_phantom_acupoints(db_session, corpus):
    """症状表首列不全是穴名：别名必须回指正名，碎片必须丢弃并计数，
    不能靠伪造 meridian=None 的穴位行把数据「补全」到 352 行。"""
    summary = loaders.load_corpus(db_session, corpus)
    assert db_session.scalar(select(func.count()).select_from(Acupoint)) == 346
    names = set(db_session.scalars(select(Acupoint.name)))
    assert names.isdisjoint({"十井", "天地人三皇", "月穴与京门"})
    assert summary.skipped.get("acupoint_symptom") == 4
    assert summary.counts["acupoint_symptom"] == 49

    water = db_session.scalar(select(Acupoint).where(Acupoint.name == "水沟"))
    taichong = db_session.scalar(select(Acupoint).where(Acupoint.name == "太冲"))
    links = {(s.acupoint_id, s.symptom) for s in db_session.scalars(select(AcupointSymptom))}
    assert (water.id, "急救/放血") in links
    assert (taichong.id, "四肢/关节") in links


def test_pair_formulas_get_components_and_are_not_cross_checked(db_session, corpus):
    _load(db_session, corpus)
    pairs = db_session.scalars(select(Formula).where(Formula.kind == "pair")).all()
    assert len(pairs) == 14
    for p in pairs:
        comps = db_session.scalars(
            select(FormulaComponent).where(FormulaComponent.pair_formula_id == p.id)).all()
        assert len(comps) == 2, f"{p.canonical_name} 的成分边不完整"
    assert not db_session.scalar(
        select(func.count()).select_from(FormulaVariantPair)
        .join(Formula, FormulaVariantPair.formula_id == Formula.id)
        .where(Formula.kind == "pair"))


def test_evidence_rows_deduped_and_traceable(db_session, corpus):
    _load(db_session, corpus)
    total = db_session.scalar(select(func.count()).select_from(FormulaEvidence))
    assert total == 182 + 428, f"伤寒 182 + 金匮去重 428，实得 {total}"
