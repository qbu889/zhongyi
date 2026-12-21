#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汉唐医案索引 —— 从《汉唐中医经典文章医案集》《倪海厦文集》按日期分条抽取。

产出:
  1) distilled/06-医案/汉唐诊疗日志.md   —— 有实际诊疗记录的条目(含病名/摘要/方/穴)
  2) distilled/06-医案/汉唐文章目录.md   —— 其余论述型文章目录

用法: python3 scripts/case_extract.py <医案集.txt> <文集.txt>
"""
import re, sys
from collections import Counter

DATE_A = re.compile(r'^.{0,40}[（(]\s*\d{1,2}/\d{1,2}/\d{4}')
DATE_B = re.compile(r'^\s*\d{1,2}/\d{1,2}/\d{4}')

ILLS = ['乳癌', '肺癌', '肝癌', '胃癌', '大肠癌', '直肠癌', '淋巴癌', '血癌', '白血病', '脑瘤', '骨癌',
        '摄护腺癌', '前列腺癌', '子宫颈癌', '卵巢癌', '胰脏癌', '鼻咽癌', '红斑性狼疮', '狼疮',
        '硬皮症', '乾癣', '银屑病', '湿疹', '风湿', '关节炎', '痛风', '糖尿病', '高血压', '心脏病',
        '中风', '帕金森', '癫痫', '失眠', '忧郁', '焦虑', '感冒', '流感', '咳嗽', '气喘', '哮喘',
        '鼻炎', '肝炎', '肝硬化', '肾衰竭', '尿毒', '洗肾', '结石', '痔疮', '子宫肌瘤', '不孕',
        '痛经', '阳痿', '疝气', '牛皮癣', '疱疹', '带状疱疹', '坐骨神经痛', '椎间盘', '五十肩',
        '膝痛', '腰痛', '偏头痛', '眩晕', '贫血', '甲亢', '甲状腺', '鼻窦炎', '胃溃疡', '十二指肠',
        '便秘', '腹泻', '水肿', '腹水', '咳血', '血尿', '蛋白尿', '频尿']

HT = re.compile(r'汉唐\s*[-—－]?\s*(\d{1,3})\s*(?:号|號)?')

CANCERS = ['肺癌', '肝癌', '胃癌', '乳癌', '大肠癌', '直肠癌', '淋巴癌', '血癌', '白血病', '脑瘤',
           '骨癌', '摄护腺癌', '前列腺癌', '子宫颈癌', '卵巢癌', '胰脏癌', '鼻咽癌', '舌癌', '食道癌',
           '膀胱癌', '皮肤癌', '喉癌', '胆囊癌', '肾癌', '骨髓癌', '淋巴瘤', '肿瘤', '黑色素瘤',
           '贲门癌', '小肠癌']


def load_formulas(path):
    names = []
    for l in open(path, encoding='utf-8'):
        if l.startswith('|') and '|---' not in l:
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if c and len(c) >= 3 and c[0] and c[0] != '方名' and len(c[0]) >= 2:
                names.append(c[0])
    return sorted(set(names), key=len, reverse=True)


def load_acupoints(path):
    pts = []
    for l in open(path, encoding='utf-8'):
        if not l.startswith('|'):
            continue
        c = [x.strip() for x in l.strip().strip('|').split('|')]
        if len(c) == 3 and c[1] in ('井穴', '荥穴', '输穴', '经穴', '合穴', '原穴', '络穴', '郄穴', '募穴', '—', ''):
            if c[0] and c[0] not in ('穴位', '经脉'):
                pts.append(c[0])
    return sorted(set(pts), key=len, reverse=True)


def split_entries(src):
    lines = src.split('\n')
    marks = [i for i, l in enumerate(lines) if DATE_A.match(l) or DATE_B.match(l)]
    out = []
    for k, i in enumerate(marks):
        end = marks[k + 1] if k + 1 < len(marks) else len(lines)
        block = lines[i:end]
        head = block[0].strip()
        body = '\n'.join(block[1:])
        title = re.sub(r'[（(]?\s*\d{1,2}/\d{1,2}/\d{4}.*$', '', head).strip(' .。,，-—')
        if not title:
            j = i - 1
            while j >= 0 and not lines[j].strip():
                j -= 1
            if j >= 0 and len(lines[j].strip()) <= 30 and not lines[j].strip().endswith('。'):
                title = lines[j].strip()
        m = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', head)
        out.append({'date': m.group(1) if m else '', 'title': title, 'body': body})
    return out


def date_key(d):
    try:
        dd, mm, yy = d.split('/')
        return (yy, mm, dd)
    except Exception:
        return ('9', '9', '9')


def main(case_path, wenji_path, out_dir='distilled/06-医案'):
    fnames = load_formulas('distilled/方剂库-经方组成.md')
    pts = load_acupoints('distilled/05-针灸/十二经穴位库.md')

    raw = []
    for path, tag in [(case_path, '医案集'), (wenji_path, '文集')]:
        for e in split_entries(open(path, encoding='utf-8').read()):
            e['src'] = tag
            raw.append(e)

    # 去重(同文重复收录)
    seen = {}
    for e in raw:
        key = re.sub(r'\s+', '', e['body'])[:120]
        if key not in seen:
            seen[key] = e
    entries = [e for e in seen.values() if len(re.sub(r'\s+', '', e['body'])) >= 60]

    cases, articles = [], []
    for e in entries:
        f = re.sub(r'\s+', '', e['body'])
        e['flat'] = f
        is_case = bool(re.search(r'\d{1,3}\s*岁', f)) and any(
            k in f for k in ('来诊', '求诊', '看诊', '就诊', '复诊', '病人', '患者'))
        e['ills'] = [x for x in ILLS + CANCERS if x in f]
        e['fs'] = [n for n in fnames if n in f]
        e['ht'] = sorted(set('HT-' + x for x in HT.findall(f)))
        e['pts'] = [p for p in pts if p in f]
        (cases if is_case else articles).append(e)

    cases.sort(key=lambda x: date_key(x['date']))
    articles.sort(key=lambda x: date_key(x['date']))

    L = ['# 汉唐诊疗日志（按日期索引）', '',
         f'> 源：`text/倪海厦汉唐中医经典文章医案集.txt`、`text/倪海厦文集及医桉最新版.txt`。',
         f'> 去重后共 {len(entries)} 条日期分条，其中 **{len(cases)} 条含实际诊疗记录**（年龄+就诊/病人描述），'
         f'其余 {len(articles)} 条为论述文章（见 `汉唐文章目录.md`）。',
         '> 「方」「穴」列为已知方名库(242首)/335穴白名单在正文中命中的结果，供定位用，非人工标注。',
         '> 汉唐系列方剂(HT-nn)与经方同列。', '',
         '| # | 日期 | 病名 | 摘要 | 方 | 穴 |',
         '|---|---|---|---|---|---|']
    for i, e in enumerate(cases, 1):
        ill = '、'.join(dict.fromkeys(e['ills'][:4])) or '—'
        fs = '、'.join(e['fs'] + e['ht'])[:70] or '—'
        pt = '、'.join(e['pts'])[:50] or '—'
        L.append(f"| {i} | {e['date']} | {ill} | {e['flat'][:70]} | {fs} | {pt} |")
    L += ['', '---', '*自动生成：`scripts/case_extract.py`*']
    open(f'{out_dir}/汉唐诊疗日志.md', 'w', encoding='utf-8').write('\n'.join(L) + '\n')

    A = ['# 汉唐文章目录（论述型，按日期）', '',
         f'> 与 `汉唐诊疗日志.md` 互补：本表为 {len(articles)} 篇非诊疗日志型文章（时评/理论/医论）。',
         '> 标题为原文自带的文章标题（无标题时取正文首句）。', '',
         '| # | 日期 | 标题 | 首句 |', '|---|---|---|---|']
    for i, e in enumerate(articles, 1):
        t = (e['title'] or '—').replace('|', '/')[:40]
        A.append(f"| {i} | {e['date']} | {t} | {e['flat'][:70]} |")
    A += ['', '---', '*自动生成：`scripts/case_extract.py`*']
    open(f'{out_dir}/汉唐文章目录.md', 'w', encoding='utf-8').write('\n'.join(A) + '\n')

    print('去重条目:', len(entries), '| 医案:', len(cases), '| 文章:', len(articles))
    print('医案有方:', sum(1 for e in cases if e['fs'] or e['ht']), '有穴:', sum(1 for e in cases if e['pts']))
    print('Top病名:', Counter(x for e in cases for x in e['ills']).most_common(12))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])