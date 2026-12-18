# L3
# Input: Same-server catalog object, original title and unmodified UTC seconds.
# Output: Verified announcement periods and JP recruitment terms.
# Pos: Haneoka catalog conversion. See ../L2-2.md.
# Effects: None.
from dataclasses import replace

from ...domain.info_catalog import NoticePeriod


# /{server}/ja/announcements/{id}/ (intl: zh-CN). Keys use both catalog endpoints.
_EVENT = '聖なる灯の下、迷い子たちは'
_STARS = 'ルミエール・ド・ノエルガチャ'
_JP_START = 1796796000
_INTL_START = 1796785200
_EVENT_END = 1797573599
_STARS_END = 1797659999
_PERIODS = {
    ('jp', 2, 8, _EVENT, _JP_START, _EVENT_END): NoticePeriod('jp', 129, 1796803200, _EVENT_END),
    ('intl', 2, 8, _EVENT, _INTL_START, _EVENT_END): NoticePeriod('intl', 100004, 1796796000, _EVENT_END),
    ('jp', 'stars', 30, _STARS, _JP_START, _STARS_END): NoticePeriod('jp', 128, 1796803200, _STARS_END),
    ('intl', 'stars', 30, _STARS, _INTL_START, _STARS_END): NoticePeriod('intl', 100003, 1796796000, _STARS_END),
    ('jp', 'stars', 26, '誰が為のサクリファイスガチャ', 1795932000, 1796828399):
        NoticePeriod('jp', 117, 1795932000, 1796828399),
}


def notice_period(server, kind, ident, title, start, end):
    return _PERIODS.get((server, kind, ident, title, start, end))


def event_opening_unconfirmed(server, ident, start, end, now):
    """Wait for a matching title and type before switching a possibly rescheduled event."""
    return any(isinstance(kind, int) and (srv, eid, first, last) == (server, ident, start, end)
               and now < notice.start_at
               for (srv, kind, eid, _, first, last), notice in _PERIODS.items())


# These are dedicated ticket-use periods. The shop and pack have separate terms.
_TICKET_PERIODS = {
    (32, 2000015, 'ルミエール・ド・ノエル SPシール交換所チケット専用 PickUp SSR確定チケットガチャ',
     _JP_START, 1800856799): NoticePeriod('jp', 128, 1796803200, 1800856799),
    (33, 2000016, 'ルミエール・ド・ノエル SPシール交換所チケット専用 SSRメンバー確定チケットガチャ',
     _JP_START, 1800856799): NoticePeriod('jp', 128, 1796803200, 1800856799),
    (34, 2000017, 'クリスマス SSR確定チケットガチャ',
     _JP_START, 1800251999): NoticePeriod('jp', 130, 1796803200, 1800251999),
    (35, 2000018, 'クリスマス 期間限定SSR確定チケットガチャ',
     _JP_START, 1800251999): NoticePeriod('jp', 130, 1796803200, 1800251999),
}
_PACK_SALE = NoticePeriod('jp', 130, 1796803200, 1797573599)
_EXCHANGES = {
    (43, 7, 30, _JP_START, 1800251999): NoticePeriod('jp', 128, 1796803200, 1800251999),
    (200001, 1, 3000005, _JP_START, 1800251999): NoticePeriod('jp', 128, 1796803200, 1800251999),
}


def jp_exchange_period(offer):
    return _EXCHANGES.get((offer.shop_id, offer.currency_type, offer.currency_id, offer.start_at, offer.end_at))


def jp_sp_pool(pool):
    return ((pool.category == 'stars' and pool.notice and pool.notice.notice_id == 128)
            or (pool.id == 36 and pool.ticket_id == 2000019 and bool(pool.special_draws)))


def jp_sp_ticket(pool):
    return pool.category == 'ticket' and pool.notice is not None and pool.notice.notice_id == 128


def jp_sp_product(product):
    return (product.shop_id == 200001 and product.currency_id == 3000005
            and product.start_at == _JP_START and product.end_at == 1800251999)


def jp_terms(pool):
    if pool.category == 'stars' and pool.notice and pool.notice.notice_id == 128:
        return replace(pool, special_draws=(
            'Premium 每日免费单抽不获招募点数和 SP 贴纸。',
            'T.G.W CARD 指定免费次数不获 SP 贴纸。'))
    if pool.category != 'ticket' or pool.start_at != _JP_START:
        return pool
    identity = pool.id, pool.ticket_id, pool.end_at
    title = pool.names.get('ja')
    notice = _TICKET_PERIODS.get((pool.id, pool.ticket_id, title, pool.start_at, pool.end_at))
    if notice and notice.notice_id == 130:
        return replace(pool, notice=notice, ticket_source='圣诞礼包（公告 #130）', ticket_sale=_PACK_SALE,
                       ticket_obtain_until=_PACK_SALE.end_at)
    if notice:
        return replace(pool, notice=notice)
    if (identity == (36, 2000019, _STARS_END) and pool.ticket_from_event
            and title == 'ルミエール・ド・ノエル チケットガチャ'):
        # JP notice #129: normal trials 1–5 and five personal score milestones.
        # The number awarded is independent of the price of a ten-draw.
        return replace(pool, ticket_source='第 8 期试炼等级与个人总高分奖励（公告 #129）',
                       ticket_obtain_until=_EVENT_END, ticket_reward_count=10,
                       special_draws=('活动券抽取可获 SP 贴纸，不获招募点数。',))
    return pool
