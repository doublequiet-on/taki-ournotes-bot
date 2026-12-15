"""Compact Lv.1–5 readings for the handwritten and window themes."""
import re
from decimal import Decimal
from .facts import attributes

def display(text):
    return re.sub('(\\d+)\\.0(?=%|秒)', '\\1', text)

def condense(info):
    ident = info['skillId']
    kind = info['kind']
    source = info['sourceTexts']
    vals = [display(z) for z in source]

    def series(pattern, idx=1):
        matches = [re.search(pattern, row) for row in vals]
        if not all(matches):
            raise ValueError('inconsistent member data')
        return [x[idx] for x in matches]

    def add(condition, values=None, **kw):
        info['clauses'].append(dict(condition=condition, values=values or [], **kw))

    def bp(values):
        return [int(Decimal(x.rstrip('%')) * 100) for x in values]
    percent = '(\\d+(?:\\.\\d+)?%)'
    numbers = [re.findall(percent, row) for row in vals]
    final = vals[-1]
    if kind == 'leader':
        if not 1 <= ident <= 74 or ident == 73:
            raise ValueError('new leader effect')
        if not all(numbers):
            raise ValueError('unsupported score text')
        first = [v[0] for v in numbers]
        heading = final.split(first[-1])[0].replace('\n', '').replace('属性的成员', '成员的').replace('属性成员', '成员')
        if not heading.endswith('提升'):
            heading += '提升'
        heading = re.sub('(MyGO!!!!!|millsage|一家Dumb Rock!|Ave Mujica|梦限大MewType)成员', '\\1 成员', heading)
        add(heading, first)
        if ident in (61, 62, 74):
            remain = final.partition('\n')[2]
            if not all((t.partition('\n')[2] == remain for t in vals)):
                raise ValueError('inconsistent member data')
            spec = re.search('最多(\\d+)[人名].*?全体成员的(.+?)值提升(\\d+)%.*?最高(\\d+)%', remain, re.S)
            if not spec:
                raise ValueError('unsupported stack')
            count, stat, step, cap = spec.groups()
            if not int(step) * int(count) == int(cap):
                raise ValueError('inconsistent member data')
            if ident == 74:
                if not '并非【COMBO】' in remain:
                    raise ValueError('inconsistent member data')
                cond = '每编入 1 名激奏技能非 COMBO 的成员'
            else:
                color, = re.findall('与(.+?)不同的成员', remain)
                cond = f'每编入 1 名非{color}属性成员'
                info['annotation'] = dict(type='memberStack', values=[bp(first)], band=info['band'], stat={'技巧': 1001, '形象': 1002, '表演': 1003}[stat], excluded=attributes.index(color), count=int(count), step=int(step) * 100)
            add(f'{cond}，全体成员{stat}值额外提升 {step}%。最多 {count} 名，上限 {cap}%。', breakBefore=f'最多 {count} 名')
        elif len(numbers[-1]) == 2:
            second = [v[1] for v in numbers]
            cond = final.split('并且', 1)[-1].split(second[-1])[0].strip()
            cond = cond.replace('再提升', '额外提升')
            if '带有【' in cond:
                if not len(set(second)) == 1:
                    raise ValueError('inconsistent member data')
                (req, slot, stat), = re.findall('带有【(.+?)】(演出|激奏)技能的成员(.+?)值提升', cond)
                add(f'{slot}技能为 {req} 的成员，{stat}值额外提升 {second[-1]}。')
            else:
                if not cond.endswith('额外提升'):
                    cond = cond.removesuffix('提升') + '额外提升'
                add(cond, second)
        elif not all((len(z) == 1 for z in numbers)):
            raise ValueError('inconsistent member data')
    elif kind == 'live':
        if not 1 <= ident <= 10:
            raise ValueError('new live effect')
        seconds = series('(\\d+)秒')[0]
        if not all((f'{seconds}秒' in t for t in vals)):
            raise ValueError('inconsistent member data')
        if not all(numbers):
            raise ValueError('unsupported score text')
        first = [v[0] for v in numbers]
        if '发动时若LIFE' in final:
            threshold = series('LIFE在(\\d+)及以上')[0]
            if not all((f'LIFE在{threshold}及以上' in t for t in vals)):
                raise ValueError('inconsistent member data')
            second = [v[1] for v in numbers]
            add(f'{seconds} 秒内得分提升', first)
            add(f'发动时 LIFE ≥ {threshold}，得分提升至', second)
            info['annotation'] = dict(type='lifeScore', values=[bp(first), bp(second)], seconds=int(seconds), threshold=int(threshold))
        elif 'GOOD' in final:
            second = [v[1] for v in numbers]
            add(f'{seconds} 秒内，PERFECT 及以上得分提升', first)
            add('出现 GOOD 及以下判定前，提升至', second)
            info['annotation'] = dict(type='perfectScore', values=[bp(first), bp(second)], seconds=int(seconds))
        elif 'PERFECT' in final:
            add(f'【判定】{seconds} 秒内，PERFECT 及以上得分提升', first)
        else:
            add(f'【简单】{seconds} 秒内得分提升', first)
    elif ident in (1, 2, 3, 4, 5, 6, 7, 8, 9, 22, 23, 24):
        mode = final.split('激奏期间')[0]
        if not all((t.startswith(mode + '激奏开始后') and t.split('\n', 1)[1] == final.split('\n', 1)[1] for t in vals[:4])):
            raise ValueError('inconsistent member data')
        duration = [x + ' 秒' for t in vals[:4] for x in re.findall('开始后(\\d+)秒内', t)] + ['全程']
        effect = final.split('\n')[1].replace('激奏COMBO', '激奏 COMBO ').replace('JUST获', 'JUST 获')
        effect = effect.replace('量提升', '量 +') if mode != 'LUCK' else effect
        condition = mode + ' 激奏开始后，' + effect
        if mode == 'LUCK':
            condition = 'LUCK 激奏中，' + effect
        if ident >= 22:
            condition += '。同一时段内，BAD 及更差判定的 LIFE 损失减少 ' + numbers[-1][-1] + '。'
        add(condition, duration, label='持续时间')
    elif ident in (10, 11):
        cap = series('最多(\\d+)次')[0]
        add('JUST 激奏期间，每达成指定次数的 JUST，获得量 +1（最多 ' + cap + ' 次）', series('每达成(\\d+)次'), label='所需次数')
    elif ident == 13:
        add('激奏 COMBO 保持在指定数值以上时，激奏 COMBO 获得量 +' + series('提升(\\d+)')[0], series('在(\\d+)以上'), label='COMBO 门槛')
    elif ident in (14, 15):
        add('触发 LUCKY RUSH 时，获得 LUCK pt', [x + ' pt' for x in series('＋(\\d+)pt')])
    elif ident in (16, 17, 18, 19):
        base, improved = re.findall('获得量提升(\\d+)', final)
        trigger = '从第 1 次 JUST 判定起，JUST' if ident in (16, 17) else '激奏 COMBO 不断时，激奏 COMBO'
        add(f'{trigger} 获得量 +{base}。达到 LIFE 门槛时改为 +{improved}。', series('LIFE在(\\d+)以上'), label='LIFE 门槛')
    elif ident in (20, 21):
        add('LUCK 激奏开始时，抽选条累积 ' + numbers[-1][1] + ' 的发动概率', [v[0] for v in numbers])
        add('LIFE ≥ ' + series('LIFE在(\\d+)及')[0] + ' 时，发动概率提升至', [v[2] for v in numbers])
    else:
        raise ValueError('unknown skill form')
    if not all((len(x['values']) in (0, 5) for x in info['clauses'])):
        raise ValueError('inconsistent member data')
    return info
