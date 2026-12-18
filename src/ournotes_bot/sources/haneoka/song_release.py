"""Regional availability dates and event-specific attributes, from one catalog snapshot."""
from datetime import datetime, timedelta, timezone

_JST = timezone(timedelta(hours=9))

# Launch roster, checked against the JP and intl titles and all four game levels.
# Global release date: https://haneoka.org/intl/es/announcements/2251799813785253/
# https://wikiwiki.jp/on_database/楽曲リスト
# Day precision only: https://prtimes.jp/main/html/rd/p/000009767.000014827.html
# The master uses a January placeholder for these songs. Never apply by date alone.
_LAUNCH = {
    100001: ('迷星叫', (9, 13, 20, 25)),
    100002: ('壱雫空', (7, 14, 21, 27)),
    100003: ('碧天伴走', (7, 12, 19, 27)),
    100004: ('影色舞', (6, 11, 18, 25)),
    100005: ('潜在表明', (6, 15, 18, 23)),
    100006: ('音一会', (8, 13, 18, 25)),
    100007: ('春日影 (MyGO!!!!! ver.)', (6, 11, 15, 20)),
    100008: ('詩超絆', (11, 14, 19, 26)),
    100009: ('迷路日々', (7, 12, 17, 27)),
    100010: ('無路矢', (8, 13, 17, 23)),
    100011: ('名無声', (6, 10, 20, 25)),
    100012: ('歩拾道', (6, 16, 19, 23)),
    100013: ('端程山', (10, 13, 19, 24)),
    100014: ('砂寸奏', (6, 13, 20, 24)),
    100015: ('焚音打', (10, 15, 23, 29)),
    100016: ('聿日箋秋', (8, 11, 17, 25)),
    100093: ('往欄印', (8, 15, 23, 28)),
    100017: ('証命讃歌', (8, 13, 22, 26)),
    100018: ('ないものねだり', (7, 13, 21, 25)),
    100021: ('青春コンプレックス', (8, 13, 20, 25)),
    100019: ('シャルル', (6, 12, 16, 21)),
    100105: ('ホワイトノイズ', (6, 13, 18, 24)),
    100026: ('Ave Mujica', (8, 13, 21, 27)),
    100027: ('KiLLKiSS', (8, 13, 21, 28)),
    100028: ('Imprisoned XII', (7, 12, 17, 22)),
    100029: ('Crucifix X', (8, 11, 16, 23)),
    100030: ('八芒星ダンス', (7, 15, 17, 26)),
    100031: ('顔', (7, 11, 17, 24)),
    100032: ('天球(そら)のMúsica', (7, 15, 18, 25)),
    100033: ('Symbol I : △', (8, 13, 19, 26)),
    100034: ('Symbol II : 🜁', (8, 11, 20, 25)),
    100035: ('Symbol III : ▽', (5, 9, 15, 21)),
    100036: ('Symbol IV : 🜃', (8, 13, 17, 24)),
    100037: ('Ether', (8, 11, 18, 26)),
    100038: ('黒のバースデイ', (6, 13, 20, 26)),
    100039: ('Choir ‘S’ Choir', (6, 13, 18, 25)),
    100040: ('Mas?uerade Rhapsody Re?uest', (10, 15, 22, 28)),
    100092: ('碧い瞳の中に', (5, 9, 15, 21)),
    100096: ('The Whole Blue World', (10, 13, 19, 27)),
    100042: ('堕天', (9, 14, 18, 26)),
    100041: ('残酷な天使のテーゼ', (6, 13, 17, 23)),
    100043: ('暗黒天国', (6, 12, 20, 25)),
    100044: ('KINGS', (7, 12, 17, 24)),
    100050: ('†animaるパーティ†開催中†', (7, 12, 19, 26)),
    100051: ('エンプティパペット', (9, 14, 18, 26)),
    100052: ('限界現実サバイブ天使', (8, 12, 19, 27)),
    100053: ('ビッグマウス', (7, 13, 17, 24)),
    100054: ('夢現妄想世界', (6, 12, 19, 26)),
    100055: ('コハク', (8, 14, 19, 25)),
    100058: ('真夜中遊園地', (9, 14, 21, 26)),
    100059: ('チューニング', (5, 11, 17, 23)),
    100060: ('超惑星Xへの旅', (6, 13, 20, 26)),
    100094: ('TearJerker', (8, 14, 18, 25)),
    100095: ('Face The Next', (8, 13, 18, 24)),
    100097: ('in my words', (7, 14, 19, 25)),
    100098: ('愛は衝動', (7, 13, 18, 24)),
    100056: ('これはぼくたちの生存のあらすじ', (9, 14, 23, 27)),
    100057: ('うちゅうのふしぎ', (5, 10, 16, 22)),
    100063: ('オリオンをなぞる', (6, 12, 19, 23)),
    100062: ('唱', (8, 12, 17, 23)),
    100064: ('UNDEAD', (9, 14, 20, 24)),
    100061: ('六兆年と一夜物語', (7, 13, 21, 26)),
    100069: ('起死開戦', (8, 13, 21, 28)),
    100110: ('カーネーションの咲く日に', (7, 14, 20, 26)),
    100071: ('鳴らす', (8, 13, 18, 25)),
    100070: ('everscape', (7, 14, 20, 28)),
    100076: ('ロウワー', (6, 13, 19, 26)),
    100074: ('Pretender', (5, 11, 17, 22)),
    100072: ('青のすみか', (6, 10, 16, 21)),
    100075: ('unravel', (5, 13, 18, 24)),
    100080: ('ホーミー・タイッ！！', (10, 15, 22, 26)),
    100082: ('ピースフル・ピーシーズ！', (7, 14, 20, 26)),
    100106: ('Keep on Riddim', (9, 14, 22, 27)),
    100081: ('ジャイアント・キラー・チューン', (5, 14, 20, 23)),
    100087: ('イケナイ太陽', (8, 13, 17, 21)),
    100088: ('革命道中', (6, 11, 17, 23)),
    100083: ('Mela!', (5, 10, 17, 23)),
    100085: ('サムライハート(Some Like It Hot!!)', (5, 12, 17, 23)),
    100091: ('春日影', (5, 11, 16, 22)),
}


# Approved Chinese display titles. Require the JP title and both uncorrected endpoints.
_EVENT_TITLES = {
    (7, '光、ゆびのすきまから。', 1795932000, 1796709599): '光，自指缝间洒落。',
    (8, '聖なる灯の下、迷い子たちは', 1796796000, 1797573599): '圣夜华灯下，迷途的孩子们',
}


def launch_song(row, levels):
    return _LAUNCH.get(row["musicId"]) == (row["musicTitle"][0], levels)


def availability(row, charts, events, activities, *, zone=None, server='jp'):
    """Use only same-server links matched by ID and raw start in convert_info.

    The announcement time, if any, controls display and first play. A link
    alone does not imply that the song was available before normal release.
    """
    def _date(timestamp):
        return datetime.fromtimestamp(timestamp, zone or _JST).strftime('%Y/%m/%d %H:%M')

    ident = row['musicId']
    dates = row.get('publishedAt')
    published = dates[0] if isinstance(dates,list) and dates else None
    normal = published/1000 if published else None
    first = normal
    linked = []
    for event in activities:
        tracks = event.trial_songs or event.challenge_songs
        track = next((s for s in tracks if s.id == ident), None)
        window = event.notice or event
        if not track or not window.start_at or not window.end_at:
            continue
        raw = events[str(event.id)]
        early = bool(normal and window.end_at < normal and raw.get('musicId') == ident
                     and row.get('eventPublishedAt') == round(event.start_at*1000))
        if early:
            first = min(first, window.start_at)
        bonuses = [v for group in event.details if group.name == '加成' for v in group.facts]
        bands = tuple(dict.fromkeys(b for v in bonuses for b in v.bonus_band_names))
        colors = tuple(dict.fromkeys(v.bonus_attribute for v in bonuses if v.bonus_attribute))
        original = event.names.get('ja') or event.title
        title = (_EVENT_TITLES.get((event.id, original, event.start_at, event.end_at), event.title)
                 if server == 'jp' else event.title)
        linked.append(dict(id=event.id, title=title, titles={**event.names, 'zh': title}, image=event.image_url,
                           mode='演出试炼' if event.trial_songs else '挑战演出',
                           start=_date(window.start_at), end=_date(window.end_at),
                           normal=_date(normal) if early else '', bands=bands,
                           colors=colors, attribute=track.attribute))
    linked.sort(key=lambda e:e['start'], reverse=True)
    if published == 1767193200000:
        match = launch_song(row, tuple(c.level for c in charts))
        release = '2026/09/24' if match else ''
    else:
        release = _date(first).removesuffix(' 00:00') if first else ''
    return {'available_at': release, 'song_events': linked}
