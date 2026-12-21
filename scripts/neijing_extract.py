#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""《黄帝内经·素问》(倪海厦人纪版) 篇目总览 —— 69篇索引 + 原文首句 + 主题标签。

用法: python3 scripts/neijing_extract.py <黄帝内经.txt> <输出.md>
"""
import re, sys

CN = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}


def cn2num(s):
    if s == '十':
        return 10
    if len(s) == 1:
        return CN.get(s, 0)
    if s.startswith('十'):
        return 10 + CN.get(s[1], 0)
    if '十' in s:
        a, b = s.split('十')
        return CN.get(a, 0) * 10 + (CN.get(b, 0) if b else 0)
    return CN.get(s, 0)


# 主题标签: 按篇名人工归类（优先于关键词，避免误判）
TOPIC = {
    '上古天': '养生', '四气调神': '养生', '生气通天': '养生',
    '金匮眞言': '藏象', '阴阳应象': '阴阳', '阴阳离合': '阴阳', '阴阳别论': '阴阳',
    '灵兰秘典': '藏象', '六节藏象': '藏象', '五藏生成': '藏象', '五藏别论': '藏象',
    '异法方宜': '治则', '移精变气': '治则', '汤液醪醴': '治则',
    '玉版论要': '诊法', '诊要经终': '诊法', '脉要精微': '诊法', '平人气象': '诊法',
    '玉机眞藏': '诊法', '三部九候': '诊法', '经脉别论': '经络',
    '脏气法时': '藏象', '宣明五气': '藏象', '血气形志': '经络',
    '宝命全角': '治则', '离合眞邪': '治则', '太阴明': '病机', '阳明脉解': '病机',
    '热论': '病机', '刺热': '治则', '评热病': '病机', '逆调': '病机', '疟论': '病机',
    '刺疟': '治则', '气厥': '病机', '欬论': '病机', '举痛': '病机', '腹中': '病机',
    '刺腰痛': '治则', '风论': '病机', '痿论': '病机', '厥论': '病机', '病能': '病机',
    '奇病': '病机', '大奇': '病机', '脉解': '病机',
    '刺要': '治则', '刺齐': '治则', '刺禁': '治则', '刺志': '治则', '针解': '治则',
    '长刺节': '治则', '皮部': '经络', '经络论': '经络', '气穴': '经络', '气府': '经络',
    '骨空': '经络', '水热穴': '经络', '调经': '治则', '缪刺': '治则', '四时刺逆从': '治则',
    '标本病传': '诊法', '着至教': '诊法', '示从容': '诊法', '疏五过': '诊法', '征四失': '诊法',
    '阴阳类': '阴阳', '方盛衰': '诊法', '解经微': '诊法',
}

# 源文 OCR 错号修正: 篇名 -> 正确篇序
NUM_FIX = {'举痛论': 39}


def tag_of(name):
    for k, v in TOPIC.items():
        if k in name:
            return v
    return '其他'


def main(src_path, out_path):
    src = open(src_path, encoding='utf-8').read()
    heads = [(m.start(), m.group(1), cn2num(m.group(2)))
             for m in re.finditer(r'^([^ ，。\n]{2,12})篇第([一二三四五六七八九十]+)', src, re.M)]
    fixed = []
    for pos, name, num in heads:
        name = name.strip('\x0c')
        for k, v in NUM_FIX.items():
            if k in name:
                num = v
        fixed.append((pos, name, num))
    heads = sorted(fixed, key=lambda x: x[2])

    rows = []
    for i, (pos, name, num) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(src)
        body = src[pos:end]
        body = body.split('\n', 1)[1] if '\n' in body else ''
        flat = re.sub(r'\s+', '', body)
        m = re.search(r'^(.{4,80}?[。？！])', flat)
        first = m.group(1) if m else flat[:60]
        rows.append((num, name, tag_of(name), first))

    L = ['# 《黄帝内经·素问》篇目总览（倪海厦人纪版）', '',
         f'> 源：`text/倪海厦人纪系列之黄帝内经.txt`。全书 81 篇，源文本实含 **{len(rows)} 篇**'
         '（缺篇见文末）。',
         '> 每篇给：篇序 · 篇名 · 主题 · 原文首句（据原文起首一句）。', '',
         '> ⚠️ 源文 OCR 错号：**举痛论** 原书为第三十九篇，源文本误作「第十九」，本表已订正。', '']
    L.append('| 篇 | 篇名 | 主题 | 原文首句 |')
    L.append('|---|---|---|---|')
    for num, name, tag, first in rows:
        L.append(f'| {num} | {name} | {tag} | {first.replace("|", "/")} |')
    L.append('')

    # 缺篇
    have = {r[0] for r in rows}
    miss = [i for i in range(1, 82) if i not in have]
    L.append(f'## 缺篇（{len(miss)} 篇）')
    L.append('')
    L.append('未在源文本中出现篇名（OCR 时可能缺页/合并）：' + '、'.join(f'第{n}篇' for n in miss))
    L.append('')
    L.append('---')
    L.append('*自动生成：`scripts/neijing_extract.py`*')
    open(out_path, 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    print(f'篇目总览: {len(rows)} 篇 -> {out_path}；缺 {len(miss)} 篇')
    from collections import Counter
    print(Counter(r[2] for r in rows))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])