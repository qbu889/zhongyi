#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""总索引生成 —— 症状 → 经方 / 汉唐方 / 针灸穴 / 本草药 四路速查。

用法: python3 scripts/build_master_index.py <输出.md>
"""
import re, sys

SYMPTOMS = [
    ('发热恶寒', ['发热', '恶寒']),
    ('头痛', ['头痛']),
    ('项强', ['项强']),
    ('咳嗽', ['咳', '咳嗽']),
    ('气喘', ['喘']),
    ('心悸', ['心悸', '心动悸']),
    ('失眠', ['失眠', '不得卧']),
    ('便秘', ['便秘', '不大便', '大便难']),
    ('下利', ['下利', '腹泻']),
    ('呕吐', ['呕吐', '呕']),
    ('胃痛/心下痞', ['胃痛', '心下痛', '心下痞']),
    ('腹痛/腹满', ['腹痛', '腹满', '绕脐痛']),
    ('眩晕', ['眩晕', '眩']),
    ('水肿', ['水肿', '水气', '浮肿']),
    ('黄疸', ['黄疸', '身黄']),
    ('小便不利', ['小便不利']),
    ('淋/尿痛', ['淋', '小便痛', '尿痛']),
    ('腰痛', ['腰痛']),
    ('关节痛/历节', ['历节', '关节', '风湿']),
    ('月经不调', ['月经', '经水']),
    ('痛经', ['痛经']),
    ('带下', ['白带', '带下']),
    ('乳痈/乳癌', ['乳痈', '乳癌', '乳房']),
    ('痔疮', ['痔']),
    ('皮肤病', ['皮肤', '疹', '癣', '疮']),
    ('鼻塞', ['鼻塞', '鼻渊', '流涕']),
    ('耳鸣', ['耳鸣']),
    ('目疾', ['目痛', '目眩', '眼', '白内障']),
    ('消渴', ['消渴', '口渴']),
    ('胸痹', ['胸痹', '胸痛', '心痛']),
    ('出血', ['出血', '吐血', '衄']),
    ('厥逆', ['四逆', '厥']),
    ('烦躁', ['烦躁']),
    ('谵语', ['谵语']),
    ('疟', ['疟']),
    ('中风', ['中风', '偏枯']),
    ('痉', ['痉']),
]


def load_shanghan():
    rows = []
    for l in open('distilled/02-伤寒论/伤寒六经方库.md', encoding='utf-8'):
        if l.startswith('|'):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) >= 3 and c[2]:
                m = re.search(r'「([^」]+)」', c[1])
                if m:
                    rows.append((m.group(1), c[2]))
    return rows


def load_jingui():
    rows = []
    for l in open('distilled/03-金匮/金匮方剂库.md', encoding='utf-8'):
        if l.startswith('|'):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) >= 3:
                m = re.search(r'「([^」]+)」', c[1])
                if m and len(c[2]) > 12 and m.group(1)[-1] in '汤丸散饮酒膏丹':
                    rows.append((m.group(1), c[2]))
    return rows


def load_hantang():
    """汉唐方: 用 索引 的 方名/主治 (最可靠), 不用讲稿关键词。"""
    rows = []
    for l in open('distilled/汉唐方剂索引.md', encoding='utf-8'):
        m = re.match(r'^\| (HT-\d+) \| ([^|]+) \|', l)
        if m:
            rows.append((m.group(1) + ' ' + m.group(2).strip(), m.group(2)))
    return rows


def load_acupoint_sections():
    secs = []
    cur = None
    for l in open('distilled/05-针灸/针灸治症取穴.md', encoding='utf-8'):
        if l.startswith('### '):
            cur = {'name': l[4:].strip(), 'rows': []}
            secs.append(cur)
        elif l.startswith('| ') and cur is not None:
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) >= 2 and c[0] not in ('穴位',) and '---' not in c[0]:
                cur['rows'].append((c[0], c[1]))
    return secs


def load_herbs():
    rows = []
    for l in open('distilled/04-神农本草经/中药库.md', encoding='utf-8'):
        if re.match(r'^\| \d+ \|', l):
            c = [x.strip() for x in l.strip().strip('|').split('|')]
            if len(c) >= 4:
                rows.append((c[1], c[3]))
    return rows


def top(name, kw, items, n=4):
    out = []
    for nm, txt in items:
        if kw in txt and nm not in out:
            out.append(nm)
        if len(out) >= n:
            break
    return out


def main(out_path):
    sh = load_shanghan()
    jg = load_jingui()
    ht = load_hantang()
    secs = load_acupoint_sections()
    herbs = load_herbs()

    L = ['# 中医知识库 · 总索引（入口）', '',
         '> 全库 22 篇文档的导航 + 「症状 → 方 → 穴 → 药」四路速查。',
         '> 自动生成：`scripts/build_master_index.py`。命中为原文关键词，仅供定位，须以原文/辨证为准。', '',
         '## 一、怎么查（三条路）', '',
         '| 我要… | 先看 | 再看 |', '|---|---|---|',
         '| 学理论/辨阴阳 | `01-内经/核心理论文档.md` | `01-内经/素问篇目总览.md` |',
         '| 按六经辨证 | `02-伤寒论/六经辨证框架.md` | `02-伤寒论/伤寒六经方库.md` |',
         '| 查方剂组成 | `方剂库-经方组成.md`（242 首·剂量） | `03-金匮/金匮方剂库.md`（按篇） |',
         '| 查古制换算 | `03-金匮/方剂剂量换算.md` | `03-金匮/方剂交叉校验.md` |',
         '| 查倪氏家传方 | `汉唐方剂索引.md` | `汉唐方剂辨证要点.md` |',
         '| 查中药 | `04-神农本草经/中药库.md`（379 味） | `04-神农本草经/药物按味归类.md` |',
         '| 查穴位 | `05-针灸/十二经穴位库.md`（335 穴） | `05-针灸/针灸治症取穴.md` |',
         '| 查医案 | `06-医案/临床问答对.md`（30 例） | `06-医案/汉唐诊疗日志.md`（130 条） |',
         '', '## 二、症状 → 经方 / 汉唐方 / 穴 / 药', '',
         '| 症状 | 伤寒论方（条文） | 金匮方 | 汉唐方 | 针灸取穴 | 本草药 |',
         '|---|---|---|---|---|---|']
    for name, kws in SYMPTOMS:
        a, b, c, p, h = [], [], [], [], []
        for kw in kws:
            for nm, txt in sh:
                if kw in txt and nm not in a:
                    a.append(nm)
            for nm, txt in jg:
                if kw in txt and nm not in b:
                    b.append(nm)
            for nm, txt in ht:
                if kw in txt and nm not in c:
                    c.append(nm)
            for s in secs:
                if kw in s['name']:
                    for pt, _ in s['rows']:
                        if pt not in p:
                            p.append(pt)
                for pt, tx in s['rows']:
                    if kw in tx and pt not in p:
                        p.append(pt)
            for nm, tx in herbs:
                if kw in tx and nm not in h:
                    h.append(nm)
            if len(a) >= 5:
                break
        L.append('| %s | %s | %s | %s | %s | %s |' % (
            name, '、'.join(a[:5]) or '—', '、'.join(b[:4]) or '—',
            '、'.join(c[:3]) or '—', '、'.join(p[:5]) or '—', '、'.join(h[:4]) or '—'))
    L += ['', '## 三、六经速查', '',
          '- 太阳：`02-伤寒论/伤寒六经方库.md` §太阳病（桂枝汤/麻黄汤/小青龙汤/五苓散…）',
          '- 阳明：同上 §阳明病（白虎汤/承气汤类）',
          '- 少阳：同上 §少阳病（小柴胡汤/大柴胡汤）',
          '- 太阴：同上 §太阴病（理中丸/四逆汤类）',
          '- 少阴：同上 §少阴病（四逆汤/真武汤/黄连阿胶汤）',
          '- 厥阴：同上 §厥阴病（乌梅丸/当归四逆汤）',
          '',
          '## 四、文件清单', '',
          '| 文件 | 内容 |', '|---|---|']
    import glob, os
    for p in sorted(glob.glob('distilled/**/*.md', recursive=True)):
        if os.path.basename(p) == 'README.md':
            continue
        rel = p.replace('distilled/', '')
        L.append(f'| `{rel}` | {os.path.getsize(p)//1024}KB |')
    L += ['', '---', '*自动生成：`scripts/build_master_index.py`*']
    open(out_path, 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    print('总索引写入:', out_path, len(SYMPTOMS), '个症状')


if __name__ == '__main__':
    main(sys.argv[1])