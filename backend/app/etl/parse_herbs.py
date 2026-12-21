"""中药库（《神农本草经》三版本合并，379 味）解析。

三个反直觉的实测事实决定了本模块的写法（PRD 现状问题 1/2/3）：
1. 性味有两代来源形态，解析时**气味列优先、旧标记回退**：
   - 新（2026-12-22 起语料）：`气味` 列已回填性味，379 行里 378 行非 `—`
     （实测 376 味可解析 / 2 味有文无味 / 1 味整列 `—`）；
   - 旧（2026-10-28 基线）：`气味` 列 379 行全为 `—`，性味嵌在「产地」列
     `【性味】…` 标记里（实测 283 可解析 / 8 有标记无值 / 88 无标记）。
2. `药名` 列是本经**古名**（牡桂/茈胡/梅实），现代名只出现在功效句首（「桂枝为发表解肌要药」）
   与文档开头的对照表里 → 别名必须两路合并，否则 `formula_item.herb_id` join 不上。
3. `用量` 与 `禁忌` 在同一列混排，另夹带 `【炮制】` 与整段引文；拆不出者原样进 `raw_note`，
   不做伪结构化。
"""

import re
from dataclasses import dataclass, field

from app.etl.normalizers import norm, table_rows

_FLAVOR_CHARS = "酸苦甘辛咸"
_TASTE_RUN = rf"(?:[微大淡]?[{_FLAVOR_CHARS}]){{1,3}}"
_TASTE_LEAD = re.compile(rf"^\s*味?\s*({_TASTE_RUN})")
_TASTE_AFTER_WEI = re.compile(rf"味[皆俱]?\s*({_TASTE_RUN})")
_TASTE_ANY = re.compile(rf"((?:[微大淡]?[{_FLAVOR_CHARS}])+)")
_TASTE_MODIFIER = re.compile(rf"[微大淡](?=[{_FLAVOR_CHARS}])")
# 性必须落在「性」字后、串首或标点/空白后，避免从「治寒热」这类功效文字里误取
_NATURE_VALUE = re.compile(r"(?:^|性\s*|[，,。；;、\s])((?:微|大)?[寒热温凉平])")
_MARKER = "【性味】"
_WINDOW = 40          # 旧口径标记后取值窗口；与 PRD 附录/现状问题 2 的实测口径一致
_MODERN_NAME_IN_EFFECTS = re.compile(r"^([一-鿿]{2,6})为")
# 功效句首偶尔是泛指而非药名（实测误例：「充蔚子→此药」）
_ALIAS_STOPWORDS = {"此药", "本药", "是药", "下药", "名药", "要药", "药名", "古人"}
_TABOO = re.compile(r"·\s*禁忌\s*[:：]\s*(.+?)(?=·\s*用量|$)")
_DOSAGE = re.compile(r"·\s*用量\s*[:：]\s*(.+?)(?=·|$)")
_PREPARATION = re.compile(r"【炮制】\s*(.+?)(?=【|$)")
_TASTE_SECTION = re.compile(r"^##\s*([一-鿿])经\s*·\s*([酸苦甘辛咸])味")
_BOLD_HERB = re.compile(r"\*\*([^*]+?)\*\*")
_ALIAS_PAIR = re.compile(r"([一-鿿]{2,8})=([一-鿿]{2,8})(?:\(\d+\))?")


@dataclass
class HerbRecord:
    name: str
    no: int | None = None
    flavor: str = ""
    nature: str = ""
    flavor_source_state: str = "missing"      # extracted | marker_empty（有文无味） | missing
    flavor_column_raw: str = ""               # 源表 `气味` 列原值（新语料即性味来源；旧语料恒为 `—`）
    effects: str = ""
    indications: str = ""
    dosage_note: str = ""
    taboo: str = ""
    preparation: str = ""
    raw_note: str = ""                        # 拆不出的混排原文整段
    alias: list[str] = field(default_factory=list)
    taste_group: str | None = None
    organ_group: str | None = None
    source_row_no: int | None = None


def _flavor_source(cells: list[str]) -> tuple[str, str]:
    """返回 (来源, 窗口文本)。来源 ∈ column（气味列） | marker（旧版【性味】标记） | none。

    口径：`气味` 列非占位即用该列（新语料）；否则整行拼接后取**首个**【性味】标记后的
    窗口（旧语料；标记常在「产地」列末尾且自身为空，值续在下一列——首标记 + 跨列窗口
    才能正确判定，旧语料实测 283/8/88 三态分布）。
    """
    flavor_col = norm(cells[2]) if len(cells) > 2 else ""
    if flavor_col and not _PLACEHOLDER.match(flavor_col):
        return "column", flavor_col
    row_text = norm(" ".join(cells))
    if _MARKER not in row_text:
        return "none", ""
    return "marker", row_text.split(_MARKER, 1)[1][:_WINDOW]


def _parse_taste(window: str) -> tuple[str, str]:
    """从性味窗口取 (五味, 性)，取不到给空串。

    覆盖实测的几种写法：`味辛甘,性温无毒`、`甘,微寒无毒`、`味大苦,性大寒`、
    `味淡甘,性温`、`味皆甘`、`甘味,性平`、`昧甘咸性寒`（OCR 昧→味）。
    味只收酸苦甘辛咸（去掉微/大/淡等修饰，与旧口径一致最多 3 字）；性保留 微/大 前缀。
    """
    text = norm(window).replace("昧", "味").strip()
    flavor = ""
    m = _TASTE_LEAD.match(text) or _TASTE_AFTER_WEI.search(text)
    if m:
        flavor = _TASTE_MODIFIER.sub("", m.group(1))
        text = text[m.end():]
    else:
        # 前缀不是性味（如「旋花之花,根,茎,叶俱甘滑微苦」「鲤肉甘味,性平」）：退而取首个味字
        m = _TASTE_ANY.search(text)
        if m:
            flavor = _TASTE_MODIFIER.sub("", m.group(1))[:3]
            text = text[m.end():]
    nm = _NATURE_VALUE.search(text)
    nature = nm.group(1) if nm else ""
    return flavor[:3], nature


def _first_group(pattern: re.Pattern, text: str) -> str:
    m = pattern.search(text)
    return _clean(m.group(1)) if m else ""


_PLACEHOLDER = re.compile(r"^[—－\-\s]*$")


def _clean(value: str) -> str:
    """占位符 `—` 不是内容：语料用它表示「本经未载」，直接显示会渲染出「禁忌：—」。"""
    value = value.strip().strip("。.;；").strip()
    return "" if _PLACEHOLDER.match(value) else value


def _tail_is_only_placeholder(tail: str) -> bool:
    """末列去掉 `·禁忌:` / `·用量:` 标签后若只剩破折号，就没有可展示的原文。"""
    residue = re.sub(r"·?\s*(禁忌|用量)\s*[:：]?", "", tail)
    return bool(_PLACEHOLDER.match(residue))



def _derive_alias(name: str, effects: str) -> list[str]:
    m = _MODERN_NAME_IN_EFFECTS.match(effects)
    if not m:
        return []
    modern = m.group(1)
    if modern == name or modern in _ALIAS_STOPWORDS:
        return []
    return [modern]


def parse_zhongyao(text: str) -> list[HerbRecord]:
    records: list[HerbRecord] = []
    rows = table_rows(text)
    if rows and rows[0][:2] == ["#", "药名"]:
        rows = rows[1:]

    for order, cells in enumerate(rows, start=1):
        if len(cells) < 6:
            continue
        no_raw, name, flavor_col, effects_col, origin_col, tail_col = cells[:6]
        # 气味列优先（新语料回填），占位时回退产地列的【性味】标记（旧语料）
        source, window = _flavor_source(cells[:6])
        flavor, nature = _parse_taste(window) if source != "none" else ("", "")
        # extracted=抽到味；marker_empty=有来源文本但没味；missing=两代都无来源
        state = "extracted" if flavor else ("missing" if source == "none" else "marker_empty")
        effects = norm(effects_col)
        taboo = _first_group(_TABOO, tail_col)
        dosage = _first_group(_DOSAGE, tail_col)
        records.append(
            HerbRecord(
                name=norm(name),
                no=int(no_raw) if no_raw.isdigit() else None,
                flavor=flavor,
                nature=nature,
                flavor_source_state=state,
                flavor_column_raw=flavor_col,
                effects=effects,
                indications=effects,           # 库内「功效·主治」为一栏，不人为拆分
                dosage_note=norm(dosage),
                taboo=norm(taboo),
                preparation=norm(_first_group(_PREPARATION, tail_col)),
                raw_note="" if (taboo or dosage or _tail_is_only_placeholder(tail_col)) else norm(tail_col),
                alias=_derive_alias(norm(name), effects),
                source_row_no=order,
            )
        )
    return records


def parse_taste_groups(text: str) -> dict[str, tuple[str, str]]:
    """`药物按味归类.md` → 药名: (味, 脏)。实测 5 节共 378 条，比中药库少 1 味。"""
    out: dict[str, tuple[str, str]] = {}
    current: tuple[str, str] | None = None
    for line in text.splitlines():
        m = _TASTE_SECTION.match(line.strip())
        if m:
            current = (m.group(2), m.group(1))       # (味, 脏)
            continue
        if current and line.strip().startswith("**"):
            for herb in _BOLD_HERB.findall(line):
                out[norm(herb)] = current
    return out


def parse_alias_header(text: str) -> dict[str, str]:
    """文档开头的「现代名=古名(编号)」对照表 → 现代名: 古名。"""
    out: dict[str, str] = {}
    for modern, ancient in _ALIAS_PAIR.findall(text):
        out[norm(modern)] = norm(ancient)
    return out


def merge(
    herbs: list[HerbRecord],
    taste: dict[str, tuple[str, str]],
    header_alias: dict[str, str] | None = None,
) -> list[HerbRecord]:
    header_alias = header_alias or {}
    ancient_to_modern: dict[str, list[str]] = {}
    for modern, ancient in header_alias.items():
        ancient_to_modern.setdefault(ancient, []).append(modern)

    for rec in herbs:
        group = taste.get(rec.name)
        if group:
            rec.taste_group, rec.organ_group = group
        for modern in ancient_to_modern.get(rec.name, []):
            if modern not in rec.alias:
                rec.alias.append(modern)
    return herbs
