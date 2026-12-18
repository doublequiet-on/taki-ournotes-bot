"""Choose a playable chart for each group of public trial objectives."""
from dataclasses import dataclass, replace

from .activity_infographic import source_date, source_name


@dataclass(frozen=True)
class Play:
    song_id: int
    difficulty: int
    level: int
    trial: bool
    conditions: tuple[str, ...]


@dataclass(frozen=True)
class Step:
    ex: bool
    first: int
    last: int
    plays: tuple[Play, ...]


_GOALS = {'score', 'life', 'judgement', 'combo', 'gekiso-score', 'just', 'gekiso-combo', 'luck'}


def _condition(goal):
    objective = goal['objective']
    if objective.get('fullCombo'):
        return 'FC'
    amount = objective['target']
    if objective['kind'] == 'judgement':
        grade = {2: 'BAD', 3: 'GOOD'}[objective['judgement']]
        return f'{grade}及以下≤{amount:,}'
    return {
        'life': f'LIFE ≥ {amount:,}',
        'score': f'分数 ≥ {amount:,}',
        'combo': f'COMBO ≥ {amount:,}',
    }[objective['kind']]


def _charts(master, event, trial):
    tracks = {row['liveMusicId']: row['musicType'] for row in master['trialMusic']
              if row['eventId'] == int(event['id'])}
    for key, song in master['songs'].items():
        ident = song['musicId']
        if key != str(ident) or not source_name(song['musicTitle']):
            continue
        if trial:
            if ident not in tracks:
                continue
            song = dict(song, musicType=tracks[ident])
        else:
            opened = source_date(song.get('publishedAt'))
            marks = (song.get('gekisou') or {}).get('missionTypes')
            if (not opened or opened > source_date(event['startAt']) or not marks
                    or len(marks) != 3 or set(marks) != {1, 2, 3}):
                continue
        for chart in song['difficulty']:
            diff = chart['difficulty']
            if diff not in (2, 3) or chart['scoreId'] != ident * 100 + diff:
                continue
            if not trial:
                opened = source_date(chart.get('publishedAt'))
                if not opened or opened > source_date(event['startAt']):
                    continue
            if (type(chart['playLevel']) is int and 1 <= chart['playLevel'] <= 99
                    and type(chart.get('noteCount')) is int and chart['noteCount'] > 0):
                yield song, chart


def _choose(charts, goals, trial, prefer_event):
    conditions = tuple(sorted((_condition(r) for r in goals))) if trial else ()
    choices = []
    for song, chart in charts:
        if any((g['bandId'] and g['bandId'] != song['bandId'])
               or (g['musicType'] and g['musicType'] != song['musicType'])
               or g['minimumDifficulty'] > chart['difficulty']
               or g['minimumLevel'] > chart['playLevel']
               or (g['objective']['kind'] == 'combo' and g['objective']['target'] > chart['noteCount'])
               for g in goals):
            continue
        ident = song['musicId']
        # For a band restriction or a split objective, reuse one event EXPERT chart
        # across stages when it also works in regular play. Otherwise start easy.
        repeatable = ident in prefer_event and chart['difficulty'] == 3
        key = (not repeatable, chart['playLevel'], -chart['noteCount'], ident)
        choices.append((key, Play(ident, chart['difficulty'], chart['playLevel'], trial, conditions)))
    return min(choices, key=lambda item: item[0])[1] if choices else None


def trial_steps(master, event):
    """Group consecutive levels when they have a common chart and the same mode."""
    levels = {}
    for row in master.get('trialMissions', ()):
        if row['eventId'] != int(event['id']):
            continue
        kind = row['objective']['kind']
        cells = levels.setdefault(row['level'], {})
        if (row['mode'] not in ('live', 'gekiso', 'trial') or kind not in _GOALS or kind in cells
                or type(row['ex']) is not bool
                or (kind in ('gekiso-score', 'just', 'gekiso-combo', 'luck')) != (row['mode'] == 'gekiso')):
            raise ValueError('unknown or duplicate trial objective')
        cells[kind] = row
    if not levels:
        return ()
    if set(levels) != set(range(1, len(levels) + 1)):
        raise ValueError('nonconsecutive trial levels')
    unlocked = 0
    for number in sorted(levels):
        cells = levels[number]
        rows = list(cells.values())
        ex = rows[0]['ex']
        if cells.keys() != _GOALS or any(row['ex'] != ex for row in rows) or (not ex and number != unlocked + 1):
            raise ValueError('incomplete trial level')
        if not ex:
            unlocked = number
    regular = list(_charts(master, event, False))
    tracks = list(_charts(master, event, True))
    event_ids = {song['musicId'] for song, _ in tracks}
    result = []
    for number in sorted(levels):
        rows = list(levels[number].values())
        ex = rows[0]['ex']
        current = number - unlocked if ex else number
        plays = []
        for trial, charts in ((True, tracks), (False, regular)):
            goals = [row for row in rows if (row['mode'] == 'trial') == trial]
            if goals:
                prefer = not trial and (bool(plays) or any(g['bandId'] for g in goals))
                play = _choose(charts, goals, trial, event_ids if prefer else ())
                if not play:
                    return ()
                plays.append(play)
        step = Step(ex, current, current, tuple(plays))
        if result and result[-1].ex == ex and result[-1].plays == step.plays:
            result[-1] = replace(result[-1], last=current)
        else:
            result.append(step)
    return tuple(result)
