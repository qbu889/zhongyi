#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汉唐方剂辨证要点 —— 从讲稿体抽取 91 个 HT 条目的症状/经方/穴位要点。

用法: python3 scripts/hantang_extract.py <汉唐方剂讲解.txt> <输出.md>
"""
import re, sys

HEAD = re.compile(r'^HT-(\d+)\s*(.*)$')
NOISE = re.compile(r'^（?\(?\d{4}[.．]?\d{0,2}[.．]?\d{0,2}[^）)]*（?录校.*$|^录校[:：].*$')


def load_names(index_path):
    """从现有索引取 方名/主治 对照 (HT-nn -> (name, cat))"""
    out = {}
    for l in open(index_path, encoding='utf-8'):
        m = re.match(r'^\| (HT-\d+) \| ([^|]+) \| ([^|]+) \|', l)
        if m:
            out[m.group(1)] = (m.group(2).strip(), m.group(3).strip())
    return out


def main(src, out):
    lines = open(src, encoding='utf-8').read().split('\n')
    body = [(i, l.strip()) for i, l in enumerate(lines) if i > 250 and HEAD.match(l.strip())]
    # 去重: 同编号重复出现(讲稿中偶尔重复)
    seen = {}
    for i, h in body:
        n = HEAD.match(h).group(1)
        if n not in seen:
            seen[n] = (i, h)
    body = sorted(seen.values())

    names = load_names('distilled/汉唐方剂索引.md')
    names.setdefault('HT-31', ('痛风丸', '?'))
    names.setdefault('HT-32', ('风湿丸', '?'))

    # 症状词表
    SYMP = ['发烧', '发热', '恶寒', '咳嗽', '气喘', '失眠', '便秘', '腹泻', '下利', '呕吐', '恶心',
            '胃痛', '腹痛', '头痛', '眩晕', '耳鸣', '鼻塞', '流涕', '口渴', '口苦', '咽干', '喉痛',
            '胸闷', '胸痛', '心悸', '心绞痛', '盗汗', '自汗', '水肿', '腹水', '小便不利', '频尿',
            '尿血', '血尿', '月经', '痛经', '白带', '不孕', '乳癌', '肺癌', '肝癌', '胃癌', '大肠癌',
            '血癌', '淋巴癌', '脑瘤', '糖尿病', '血压', '中风', '风湿', '痛风', '关节炎', '湿疹',
            '皮肤', '痔疮', '脱肛', '结石', '盲肠', '疝气', '忧郁', '焦虑', '贫血', '疲劳', '手脚冰冷',
            '麻', '痛', '痒', '出血', '脓', '疮', '斑', '瘤', '癌']

    fnames, pts = [], []
    for l in open('distilled/方剂库-经方组成.md', encoding='utf-8'):
        if l.startswith('|') and '|---' not in l:
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) >= 3 and c[0] and c[0] != '方名' and len(c[0]) >= 2:
                fnames.append(c[0])
    fnames = sorted(set(fnames), key=len, reverse=True)
    for l in open('distilled/05-针灸/十二经穴位库.md', encoding='utf-8'):
        if l.startswith('|'):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) == 3 and c[1] in ('井穴', '荥穴', '输穴', '经穴', '合穴', '原穴', '络穴', '郄穴', '募穴', '—', '') and c[0]:
                pts.append(c[0])
    pts = sorted(set(pts), key=len, reverse=True)

    rows = []
    for k, (i, h) in enumerate(body):
        j = body[k + 1][0] if k + 1 < len(body) else len(lines)
        seg = [x.strip() for x in lines[i:j]]
        seg = [x for x in seg if x and not NOISE.match(x) and not re.match(r'^\d{1,3}$', x)
               and not re.match(r'^HT-\d+', x) and '录校' not in x and '2006' not in x]
        txt = ''.join(seg)
        ht = HEAD.match(h).group(1)
        key = 'HT-' + ht
        # 方名：行内 or 索引
        inline = HEAD.match(h).group(2).strip()
        nm = (names.get(key, ('', ''))[0]) or inline or '—'
        # 核心句：含 "汉唐X号" 或 "治" 的句子
        sents = re.split(r'(?<=[。！？])', txt)
        core = ''
        for s in sents:
            if len(s) < 12:
                continue
            if '（2006' in s or '录校' in s:
                continue
            if ('汉唐' in s and ('号' in s or '號' in s)) or ('主治' in s) or ('治' in s and '症' in s):
                core = s if len(s) <= 90 else s[:90]
                break
        if not core:
            core = txt[:90]
        syms = [x for x in dict.fromkeys(SYMP) if x in txt][:10]
        fs = [n for n in fnames if n in txt][:6]
        ps = [p for p in pts if p in txt][:6]
        rows.append((key, nm, core.replace('|', '/'), '、'.join(syms) or '—',
                     '、'.join(fs) or '—', '、'.join(ps) or '—'))

    L = ['# 汉唐方剂 · 辨证要点（91 首）', '',
         '> 源：`text/倪海夏-汉唐中医方剂讲解.txt`（31.8 万字讲稿）。',
         '> 每首给：编号 · 方名 · 讲稿核心句(含「汉唐X号/治」的句子) · 症状关键词 · 讲稿提及的经方 · 穴位。',
         '> 关键词/经方/穴位为正文命中，非人工标注，仅供检索定位。',
         '> ⚠️ 讲稿经 OCR 为双栏拼版，偶有跨栏断句，「讲稿核心句」仅供辨识主题，读原文为准。', '',
         '| 编号 | 方名 | 讲稿核心句 | 症状关键词 | 提及经方 | 提及穴位 |',
         '|---|---|---|---|---|---|']
    for r in rows:
        L.append('| ' + ' | '.join(r) + ' |')
    L += ['', '---', '*自动生成：`scripts/hantang_extract.py`*']
    open(out, 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    print('HT 条目:', len(rows))
    print('有核心句:', sum(1 for r in rows if r[2] and r[2] != '—'))
    print('有经方:', sum(1 for r in rows if r[4] != '—'), '有穴:', sum(1 for r in rows if r[5] != '—'))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])