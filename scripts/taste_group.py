#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重新生成五味归类 —— 从《中药库.md》「气味」列的首个五味字派生主味。

用法: python3 scripts/taste_group.py <中药库.md> <输出.md>

口径（2026-12-22 起）：
- 只读中药库「气味」列（第 3 列），取该列文本里出现的第一个五味字（酸苦甘辛咸）作主味；
- 每味药只归一组（与 backend `herb.taste_group` 单值列一致），不按多味重复分组；
- 气味列占位/无五味字的药不列（2026-12-22 实测 3 味：(鼯)鼠、蜘蛛、蒴翟细叶）。

旧版口径（已废弃）：在《本经》原文 txt 里找药名「首次出现」+300 字窗口抓「味X」——
药名首次出现常在别的药条文或目录里，窗口跨条误抓下一条的药味，实测 99/378 与气味列不符
（如 大黄：首次出现在朴消条文的「与大黄入血分治火要药不同」，窗口滑到「八、滑石 味甘寒」→ 误归甘味）。
"""
import re
import sys

herb_md, out_md = sys.argv[1], sys.argv[2]
TASTE = re.compile(r'[酸苦甘辛咸]')

rows = open(herb_md, encoding='utf-8').read().splitlines()
herb_names = []
groups = {"酸": [], "苦": [], "甘": [], "辛": [], "咸": []}
missing = []
for ln in rows:
    if not ln.startswith('| '):
        continue
    cells = [c.strip() for c in ln.strip().strip('|').split('|')]
    if len(cells) < 3 or not cells[0].isdigit():      # 跳过表头/分隔行
        continue
    name, flavor_col = cells[1], cells[2]
    herb_names.append(name)
    m = TASTE.search(flavor_col)
    if m:
        groups[m.group(0)].append(name)
    else:
        missing.append(name)

organ = {"酸": "肝", "苦": "心", "甘": "脾", "辛": "肺", "咸": "肾"}
classified = sum(len(v) for v in groups.values())
L = [
    f"# 中药库·按五味归类（据中药库「气味」列 · 可归类 {classified} / {len(herb_names)} 味）",
    "> 酸入肝、苦入心、甘入脾、辛入肺、咸入肾。",
    "> 主味 = 中药库「气味」列的第一个五味字；每味只归一组，不按多味重复分组。",
    f"> 无味可归 {len(missing)} 味未列入：{'、'.join(missing) if missing else '无'}。",
    "",
]
for t in ["酸", "苦", "甘", "辛", "咸"]:
    L.append(f"## {organ[t]}经 · {t}味（{len(groups[t])}味）")
    L.append("")
    for i in range(0, len(groups[t]), 5):
        chunk = groups[t][i:i+5]
        L.append("、".join(f"**{n}**" for n in chunk))
    L.append("")

open(out_md, "w", encoding="utf-8").write("\n".join(L))
for t in ["酸", "苦", "甘", "辛", "咸"]:
    print(f"  {t}味({organ[t]}): {len(groups[t])}")
print(f"共归类 {classified}/{len(herb_names)} 味；未归: {'、'.join(missing)}")