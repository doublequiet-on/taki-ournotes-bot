# L3
# Input: Existing Song/Chart records, source selection, locale and injectable source readers.
# Output: Captured drawing inputs and exact fallback text; no platform identity or cursor.
# Pos: Application reply preparation; see ../../L2-Application.md.
# Effects: Reads chart source once; expected source failures retain existing text semantics.
from dataclasses import dataclass
from ..data import Song, Chart, localized_text, note_text
from ..sources.chart_data import ChartData, ChartDataError, load_chart_score, load_chart_data


@dataclass(frozen=True)
class ChartReply:
    song: Song
    charts: tuple[Chart, ...]
    score: dict | None
    preview: str | None
    locale: str
    notice: str
    text: str
    chart_version: tuple[str, str, str] | None = None


@dataclass(frozen=True)
class SongReply:
    song: Song
    score: dict | None
    locale: str
    band_logos: tuple[str, ...]
    text: str
    notice: str = ""
    chart_version: tuple[str, str, str] | None = None


def _chart_version(chart: ChartData | None) -> tuple[str, str, str] | None:
    if (chart is not None and chart.cache_state in ("fresh", "cached")
            and chart.release_id and chart.source_id):
        return chart.server, chart.release_id, chart.source_id
    return None


def prepare_chart_reply(song,charts,source,locale,*,game_levels=False,load_score=load_chart_score,load_data=load_chart_data):
    preview=next((c for c in charts if c.difficulty=='EXPERT'),charts[-1] if charts else None)
    score = captured = None
    notice = ''
    if preview:
        try:
            if source=='moenotes':score=load_score(song,preview)
            else:
                captured=load_data(song,preview,source=source);score=captured.score;notice=captured.notice(locale)
        except ChartDataError:
            notice='谱面暂不可用'
    text = f'{localized_text(song, "title", locale)} · ID {song.id}'
    if score is not None and notice:
        text += f' · {notice}'
    if charts:
        text += '\n' + ' / '.join(f'{c.difficulty} Lv.{c.level if game_levels else c.display_level:g} · {note_text(c.notes)}' for c in charts)
    return ChartReply(song,tuple(charts),score,preview.difficulty if preview else None,locale,notice,text,
                      _chart_version(captured))


def prepare_song_reply(song,source,locale,*,game_levels=False,load_score=load_chart_score,load_data=load_chart_data):
    from ..rendering.labels import label as ui_label
    score = captured = None
    notice = ''
    selected = next((c for c in song.charts if c.difficulty == 'EXPERT'), None)
    if selected:
        try:
            if source=='moenotes':score=load_score(song,selected)
            else:
                captured=load_data(song,selected,source=source)
                score=captured.score;notice=captured.notice(locale)
        except ChartDataError:
            notice={'en':'Chart data unavailable','ja':'譜面データ未取得'}.get(locale,'谱面资料未获取')
    logos=song.catalog.get('band_logos',[])
    text=f'{localized_text(song,"title",locale)} · ID {song.id} · '+localized_text(song,'band',locale)
    text+='\n'+' / '.join(f'{ch.difficulty} {ch.level if game_levels else ch.display_level:g} · {ch.notes if ch.notes is not None else "?"} Note' for ch in song.charts)
    if song.traits:text+='\n激奏：'+' → '.join(song.traits.missions or ())
    for key,label in (('composer','作曲'),('lyricist','作词'),('arranger','编曲')):
        text+='\n'+label+'：'+(localized_text(song,key,locale) or '未获取')
    text+='\n实装时间：'+str(song.catalog.get('available_at', song.start_at) or '未获取')
    for event in song.catalog.get('song_events', ()):
        title = event.get('titles', {}).get(locale) or event['title']
        text += f"\n{title} · {ui_label(event['mode'],locale)} #{event['id']} {event['start']}–{event['end']}"
        if event['normal']:
            text += f" · {ui_label('先行曲',locale)} · {ui_label('常规开放',locale)} {event['normal']}"
    duration=song.catalog.get('duration_ms')
    text+='\n乐曲时长（毫秒）：'+str(duration if duration is not None else '未获取')
    from ..rendering.song_art import score_present
    if score_present(score):
        from ..rendering.song_detail_layout import seconds_at
        events=score.get('events',{});bpms=events.get('bpm',[])
        text+='\nBPM：'+', '.join(str(v['bpm']) for v in bpms)
        text+='\n技能点位（秒）：'+', '.join(str(seconds_at(t,bpms)) for t in sorted(events.get('skill',[])))
    for label,rows in [('得分奖励',song.catalog.get('score_rewards',[])),('EXPERT 连击奖励',song.catalog.get('combo_rewards',{}).get('expert',[]))]:
        text+='\n'+label+'：'+' / '.join(str(row['tier'])+' '+(row['label'].get(locale) or row['label'].get('ja') or '道具')+' ×'+str(row['count']) for row in rows)
    if notice:text+='\n'+notice
    return SongReply(song,score,locale,tuple(logos),text,notice,_chart_version(captured))


def captured_catalog_notice(result, locale='zh'):
    """Present the already captured query notice without re-reading catalogue age."""
    from ..rendering.labels import label
    if result is None:return ''
    if result.catalog is not None:
        answer=result.catalog
        notice=answer.cache_notice.strip()
        if notice:return label(notice,locale)
        return label({'fresh':'资料新鲜度：新鲜','unknown':'资料新鲜度：未知'}.get(answer.cache_state,'资料新鲜度：未知'),locale)
    if result.song_selection is not None:
        warning=result.song_selection.warning.strip()
        for phrase in ('Haneoka 旧缓存；未命中不代表最新资料不存在。','Haneoka 旧缓存。'):
            warning=warning.replace(phrase,label(phrase,locale))
        return warning
    return ''
