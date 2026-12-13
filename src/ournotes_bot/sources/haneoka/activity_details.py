# L3
# Input: Same-release event details and an injected approved artwork resolver.
# Output: Immutable bonus, reward, mission and recruitment sections.
# Pos: Sources / Haneoka event projection, consumed by information catalog.
# Effects: Pure conversion; no inferred cross-event or cross-server links.
from ...domain.info_catalog import ACTIVITY_ATTRIBUTES, TRIAL_EVENT, ActivityFact, ActivitySection
import json
import math


def text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        if any(not isinstance(part, str) for part in value):
            raise ValueError('Invalid localized event text')
        return next((value[i] for i in (3, 2, 0, 1, 4) if i < len(value) and value[i]), '')
    return ''


def number(value):
    return (type(value) is int and 0 <= value <= 2**53 - 1
            or type(value) is float and math.isfinite(value) and 0 <= value <= 2**53 - 1)


def count_text(value):
    if value is None:
        return '未获取'
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError('Invalid reward count')
    return str(value)


def rows(value):
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > 20000 or any(not isinstance(row, dict) for row in value):
        raise ValueError('Invalid event detail collection')
    return value


def target_names(target):
    raw = target.get('name') if isinstance(target, dict) else None
    display = text(raw)
    if isinstance(raw, list):
        return tuple(dict.fromkeys(name.strip() for name in (display, *raw) if name.strip()))
    return (display.strip(),) if display.strip() else ()


def _tiers(effect):
    values = {}
    for item in rows(effect.get('perRank')):
        rank, value = item.get('rank'), item.get('percent')
        if type(rank) is int and 1 <= rank <= 5:
            values[rank] = value if rank not in values and number(value) else None
    return tuple(values.get(rank) for rank in range(1, 6))


def _card_fields(target):
    color, rarity = target.get('cardType'), target.get('rarity')
    return dict(card_attribute=color if type(color) is int and color in ACTIVITY_ATTRIBUTES else None,
                card_rarity=rarity if type(rarity) is int and rarity > 0 else None)


def project_details(event, artwork=lambda path: '', attribute_artwork=lambda value: ''):
    result = []
    groups = {}
    unresolved_filters = set()
    for effect in rows(event.get('effects')):
        targets = effect.get('targets', {})
        if not isinstance(targets, dict):
            raise ValueError('Invalid bonus targets')
        names = [text(target.get('name')) for target in targets.values() if isinstance(target, dict)]
        item = '徽章加成' if event.get('eventType') == TRIAL_EVENT else '活动道具加成'
        bonus_type = effect.get('bonusType')
        labels = {0: '活动 PT 加成', 1: item, 2: '战力加成'}
        kind = labels.get(bonus_type, '加成效果未确认') if type(bonus_type) is int else '加成效果未确认'
        levels = tuple(f"档位{r['rank']}：+{r['percent']}%" for r in rows(effect.get('perRank'))
                       if type(r.get('rank')) is int and r['rank'] >= 0 and number(r.get('percent')))
        constraint = {2: '成员卡', 3: '留影卡'}.get(effect.get('resourceTypeConstraint'), '')
        color = effect.get('cardType')
        color = color if type(color) is int and color in ACTIVITY_ATTRIBUTES else None
        band_names = target_names(targets.get('band'))
        character_names = target_names(targets.get('character'))
        raw = effect.get('raw')
        raw = raw if isinstance(raw, dict) else {}
        for field, source_key, resolved in (('乐队', '_bandId', band_names),
                                            ('角色', '_characterId', character_names),
                                            ('属性', '_cardType', color)):
            ident = str(raw.get(source_key, ''))
            if not resolved and ident.isdecimal() and ident.lstrip('0'):
                unresolved_filters.add(field)
        color_name = ACTIVITY_ATTRIBUTES.get(color) if not target_names(targets.get('attribute')) else None
        title = '／'.join(filter(None, (constraint, *names, color_name))) or '加成对象未确认'
        card_only = (tuple(targets) in (('memberCard',), ('supportCard',))
                     and [row.get('rank') for row in rows(effect.get('perRank'))] == [1, 2, 3, 4, 5]
                     and not color and not any(raw.get(field) for field in ('_bandId', '_characterId', '_tagId'))
                     and constraint == ('成员卡' if 'memberCard' in targets else '留影卡'))
        simple = (len(targets) == 1 and not raw.get('_tagId') and
                  (card_only or ('band' in targets and not color and not raw.get('_characterId'))
                   or ('attribute' in targets and color and not raw.get('_bandId') and not raw.get('_characterId'))
                   or ('character' in targets and not color and not raw.get('_bandId'))))
        key = (effect.get('resourceTypeConstraint'), color, json.dumps(targets, sort_keys=True, ensure_ascii=False),
               bool(simple), card_only)
        if key not in groups:
            target = next((target for target in targets.values()
                           if isinstance(target, dict) and target.get('resourceType') in (2, 3)),
                          next((target for target in targets.values() if isinstance(target, dict) and target.get('image')), {}))
            reference=(target['resourceType'],target['resourceId']) if target.get('resourceType') in (2,3) and type(target.get('resourceId')) is int else None
            picture=artwork(target.get('image')) or attribute_artwork(color)
            role=('指定成员卡' if reference and reference[0]==2 else '指定留影卡' if reference and reference[0]==3 else
                  '指定乐队' if band_names else '指定角色' if character_names else '指定属性' if color else '其他加成')
            groups[key] = (title, [], [], picture, 'wide' if reference and reference[0]==3 else 'portrait' if reference and reference[0]==2 else 'square',
                           reference, [], role, band_names, character_names, color, [], _card_fields(target))
        groups[key][11].append((kind, _tiers(effect)))
        groups[key][1].append(kind + '：' + (' · '.join(levels) if levels else '数值未获取'))
        groups[key][2].append((kind, *levels))
        values=[r['percent'] for r in rows(effect.get('perRank')) if type(r.get('rank')) is int and r['rank'] >= 0 and number(r.get('percent'))]
        if values:groups[key][6].append((kind,min(values),max(values)))
    effects = [ActivityFact(title, tuple(lines), image_url=image, table=tuple(table),image_kind=kind,reference=ref,
                            bonus_ranges=tuple(bounds),group=role,bonus_band_names=band_names,
                            bonus_character_names=character_names, bonus_attribute=color, card_only=key[-1],
                            bonus_constraint=key[0], bonus_tiers=tuple(tiers), simple_target=key[-2], **card)
               for key, (title, lines, table, image, kind, ref, bounds, role, band_names, character_names, color,
                         tiers, card) in groups.items()]
    result.append(ActivitySection('加成', tuple(effects), isinstance(event.get('effects'), list),
                                  frozenset(unresolved_filters)))
    rewards = []
    complete = isinstance(event.get('rewards'), list)
    for row in rows(event.get('rewards')):
        reward = row.get('reward', {})
        if not isinstance(reward, dict):
            raise ValueError('Invalid reward reference')
        if row.get('unresolvedRewardId'):
            complete = False
            rewards.append(ActivityFact('奖励未解析', (f"奖励 ID {row['unresolvedRewardId']}",)))
            continue
        raw = row.get('raw', {})
        if not isinstance(raw, dict):
            raise ValueError('Invalid reward conditions')
        conditions = tuple(f'{label}：{raw[key]}' for key, label in (
            ('_eventPoint', '所需活动积分'), ('_point', '所需积分'), ('_requiredPoint', '所需积分'),
            ('_rankStart', '起始名次'), ('_rankEnd', '结束名次'), ('_rank', '名次'), ('_ranking', '名次'),
            ('_loopStartEventPoint', '循环起始积分'), ('_loopEventPoint', '每轮积分'),
            ('_boxCount', '奖励箱次'), ('_limitCount', '次数上限'),
            ('_achievementCount', '达成次数')) if key in raw)
        if '_scoreRank' in raw:
            grade = {0: '未指定', 1: 'E', 2: 'D', 3: 'C', 4: 'B', 5: 'A', 6: 'S', 7: 'SS'}.get(raw['_scoreRank'], '未确认')
            conditions += ('成绩档位：' + grade,)
        probability = raw.get('_probability')
        if type(probability) in (int, float) and 0 <= probability <= 10000:
            conditions += (f'抽选概率：{probability / 100:g}%',)
        category = {'MasterChallengeLiveEventReward': '挑战LIVE结算抽选', 'MasterLiveEventReward': '普通LIVE结算抽选',
                    'MasterEventAchievementReward': '累计积分奖励', 'MasterEventAchievementLoopReward': '循环积分奖励',
                    'MasterEventRankingReward': '排名奖励', 'MasterEventBoxGachaReward': '活动奖励箱'}.get(row.get('sourceTable'), '活动奖励')
        name = text(reward.get('name')) or f"奖励 {row.get('resourceId', '未获取')}"
        count = row.get('resourceCount')
        kind = reward.get('kind')
        preview = (row.get('resourceType'), kind) in {(2, 'MemberCard'), (3, 'SupportCard'), (9, 'Stamp'), (17, 'Degree')}
        if kind == 'Degree' and any(part.startswith('[ステッカー]') for part in target_names(reward)):
            preview = False
        if preview and kind in ('Stamp', 'Degree') and type(row.get('resourceId')) is int:
            name = f"#{row['resourceId']} {name}"
        pt = raw.get('_eventPoint') if row.get('sourceTable') == 'MasterEventAchievementReward' else None
        rewards.append(ActivityFact(name, (category, f'数量：{count_text(count)}', *conditions), artwork(reward.get('image')),
                                    reward_pt=pt if type(pt) is int and pt >= 0 else None, **_card_fields(reward),
                                    reward_label='PT' if kind == 'MemberCard' and type(pt) is int and pt >= 0 else '',
                                    preview=preview,image_kind={2:'portrait',3:'wide'}.get(row.get('resourceType'),'square'),
                                    group={'MemberCard':'奖励卡牌','SupportCard':'奖励卡牌','Stamp':'活动表情','Degree':'活动称号'}.get(reward.get('kind'),'活动奖励'),
                                    reference=(row['resourceType'],row['resourceId']) if row.get('resourceType') in (2,3) and type(row.get('resourceId')) is int else None))
    result.append(ActivitySection('奖励', tuple(rewards), complete))
    missions = []
    for mission in rows(event.get('missions')):
        granted = []
        for reward in rows(mission.get('rewards')):
            ref = reward.get('reward', {})
            if not isinstance(ref, dict):
                raise ValueError('Invalid mission reward')
            granted.append(text(ref.get('name')) + ' ×' + count_text(reward.get('resourceCount'))
                           if not reward.get('unresolvedRewardId') else f"奖励 ID {reward['unresolvedRewardId']} 未解析")
        missions.append(ActivityFact(text(mission.get('description')) or '任务条件未获取', tuple(granted)))
    result.append(ActivitySection('任务', tuple(missions), isinstance(event.get('missions'), list)))
    gachas = []
    for gacha in rows(event.get('recruitments')):
        raw_id = gacha.get('id')
        ident = str(raw_id) if type(raw_id) in (str, int) else ''
        ident = ident if ident.isascii() and ident.isdecimal() and ident[0] != '0' else ''
        gachas.append(ActivityFact(text(gacha.get('title')) or '关联卡池',
                                  (f"卡池 ID {ident or '未获取'}",), artwork(gacha.get('image')),
                                  image_kind='wide', group='关联卡池', gacha_id=ident))
        for featured in rows(gacha.get('featured')):
            if featured.get('pickup') is True:
                ref = featured.get('reward') or featured.get('card') or featured
                gachas.append(ActivityFact('UP · ' + (text(ref.get('name')) or f"卡牌 {featured.get('resourceId', '未获取')}"),
                    ('成员卡' if featured.get('resourceType') == 2 else '留影卡',), artwork(ref.get('image')),
                    image_kind='portrait' if featured.get('resourceType')==2 else 'wide',group='卡池UP卡',
                    reference=(featured['resourceType'],featured['resourceId']) if featured.get('resourceType') in (2,3) and type(featured.get('resourceId')) is int else None))
    result.append(ActivitySection('卡池', tuple(gachas), isinstance(event.get('recruitments'), list)))
    return tuple(result)
