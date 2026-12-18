# L3: Manual read-only tools; host-only read identities extend grounding, never conditions.
# Closed model schemas and grounding failures use finite reason codes.
# Effects: Existing deterministic query/command paths only; no model or platform IO.
from __future__ import annotations

from dataclasses import dataclass
import re

from ..domain.model_calls import ModelError, require
from ..domain.meta_query import MetaError, MetaQuerySpec
from ..domain.knowledge import KnowledgeScope
from ..domain.regions import REGION_ALIASES
from ..sources.json_validation import decode_json
from ..structured_query import QuerySpec, QueryResult, answer_for, resolve_query
from ..commands import resolve_command, handle_command
from ..query.card_catalog import LIVE, MEMBER_LIVE
from ..query.song_metrics import parse_meta_question, execute_many
from ..query.field_query import parse_field_question
from ..query.song_conditions import extract_song_conditions
from ..query.event_cutoff_query import parse_natural_cutoff
from .on_query import information_command
from .query_capabilities import CAPABILITIES
from .query_validation import EntityEvidence, validate_capability_action, OutcomeCode, message_for


def obj(properties,required=()):
    return {'type':'object','properties':properties,'required':list(required),'additionalProperties':False}


def enum(values): return {'type':'string','enum':list(values)}
def string(limit=50): return {'type':'string','maxLength':limit}
def array(item,limit=16): return {'type':'array','items':item,'maxItems':limit}


PARAMETERS={
    'query':string(),'difficulty':enum(('', 'EASY','NORMAL','HARD','EXPERT','ALL')),
    'level_operator':enum(('', 'gte','gt','lte','lt','eq')),
    'level':{'type':['integer','null'],'minimum':1,'maximum':40},
    'page':{'type':'integer','minimum':1,'maximum':100},'integer_level':{'type':'boolean'},
    'skill_query':string(30),'skill_kind':enum(('', 'leader','live','gekisou')),
    'rarity':{'type':['integer','null'],'enum':[None,2,3,4]},
    'rarities':array({'type':'integer','enum':[2,3,4,10,20]}),
    'colors':array({'type':'integer','enum':[1,2,3,4,5]}),
    'mission_mode':enum(('', 'contains','all','pure','mixed','exact')),
    'missions':array(enum(('JUST','COMBO','LUCK'))),
    'live_categories':array(enum(LIVE)),
    'gekisou_categories':array(enum(('JUST','COMBO','LUCK'))),
    **{key:array(string()) for key in ('tags','characters','bands')},
}
METRIC_FIELDS=('song_id','band_ids','duration_seconds','level','notes','nps','bpm_first','bpm_min','bpm_max')
META_SCHEMA=obj({
    'resource_server':enum(('jp','intl')),
    'difficulty':{'type':['string','null'],'enum':['easy','normal','hard','expert',None]},
    'band_ids':array({'type':'integer','minimum':1},5),
    'filters':array(obj({'field':enum(METRIC_FIELDS),'op':enum(('eq','in','gte','lte')),
                        'value':{'anyOf':[{'type':'number'},{'type':'string'},array({'type':['integer','string']},100)]}},('field','op','value')),8),
    'order_by':array(obj({'field':enum((*METRIC_FIELDS, 'max_level')),'direction':enum(('asc','desc'))},('field','direction')),3),
    'limit':{'type':'integer','minimum':1,'maximum':50},
})


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    kind: str
    servers: tuple = ('jp',)

    def wire(self):
        return {'type':'function','function':{'name':self.name,'description':self.description,'parameters':self.schema}}


TOOLS={}
for capability in CAPABILITIES.values():
    name=capability.id.replace('.','_')
    parameters={k:PARAMETERS[k] for k in capability.allowed_parameters}
    if capability.intent=='card':
        parameters['live_categories']=array(enum(MEMBER_LIVE))
    TOOLS[name]=Tool(name,capability.description+'；条件须保留原句，缺省 page=1。',
                     obj(parameters),capability.id)
TOOLS.update({
    'site_search':Tool('site_search',
        '查 Haneoka 目录与公告。固定目录仅日服，公告支持日服和国际服英文。query取原问关键词，无词填空串。'
        '公告唯一命中时默认读正文；只查索引用 notice_view=index。可按本轮 handle 读其他详情及关联。'
        '不读任意URL、历史版本、剧情或玩家帖子，明确已有直接查询优先原工具。',
        obj({'resource':enum(('songs','cards','support_cards','characters','events','gachas','notices')),
             'server':enum(('jp','intl')),'query':string(80),'page':{'type':'integer','minimum':1,'maximum':10},
             'notice_view':enum(('body','index'))},
            ('resource','server','query')),'site'),
    'site_read':Tool('site_read','读取本轮站内搜索或关联返回的handle；不能猜ID或跨请求复用handle。',
        obj({'handle':string(20)},('handle',)),'site'),
    'chat_response':Tool('chat_response','日常聊天、玩笑、情绪或主观偏好比较，不限固定句式；没有日期数值、机制、剧情或其他待核实事实。topic选最贴近的一类，普通比较用general。followup=true只用于已确认聊天的连续追问，新话题false。混合事实问题必须选择取证工具，生成时同时承接主观部分。',
        obj({'topic':enum(('general','band','music','identity','tone','praise','comfort')),'followup':{'type':'boolean'}},('topic','followup')),'social'),
    'clarify_term':Tool('clarify_term','仅当一个别名或对象确实不清楚时，核对该词；term必须逐字取自当前原句。不能因用户聊天或比较就要求名称ID。',
        obj({'term':string(40)},('term',)),'clarification'),
    'unavailable_fact':Tool('unavailable_fact','仅用于明确要求核实的具体事实且现有工具无法覆盖，如其他游戏概率或未接入的剧情。subject逐字取自原句。普通“哪个牛逼／哪个好”没有事实指标，必须用chat_response，不能用此工具；也不得用于偏好、玩笑或有已支持工具的ON查询。不能假装已经联网查过。',
        obj({'subject':string(60)},('subject',)),'gap'),
    'visible_result':Tool('visible_result','解释或简化已成功发送的上一回答（说简单点、没懂）；只使用其仍有效的原始证据。新问题、纠错或切换区服应重新检索。',obj({}),'visible'),
    'conversation_reply':Tool('conversation_reply','简短致谢/告别，或确实缺少对象的指代请求才澄清。问偏好不是缺少查询对象。不能作为不会回答时的通用出口；不回答游戏事实。仅选择固定回复类型。',
        obj({'intent':enum(('thanks','goodbye','clarify'))},('intent',)),'conversation'),
    'song_metrics':Tool('song_metrics','歌曲级末判定时长、等级、Note、NPS、BPM 的全库筛选和排序；默认日服。时长和每首歌最高谱面等级（max_level）可省略 difficulty 或填 null；指定难度的整数等级（level）、Note、NPS、BPM 需要明确难度。保留原句条件，不补猜。覆盖不全时只报告已知范围。',
                       obj({'queries':{**array(META_SCHEMA,4),'minItems':1}},('queries',)),'meta',('jp','intl')),
    'field_query':Tool('field_query','查询原句明确要求的单个歌曲、卡或角色字段；字段由程序解析。',obj({}),'field'),
    'event_cutoff':Tool('event_cutoff','查询原句中的活动挑战歌曲榜线观测及历史；不预测、不宣称终榜。',obj({}),'cutoff',('jp','tw','kr','en')),
    'catalog_info':Tool('catalog_info','只读人物、活动、卡池、帮助或数据状态。query必须取自原句，活动/卡池可用当前、最近、历史、列表。',
        obj({'kind':enum(('character','event','gacha','help','status')),'query':string(80)},('kind','query')),'info'),
    'knowledge_search':Tool('knowledge_search','检索已审核的ON玩法教学、操作解释与规则；精确计算也先查资料，不能零工具猜测或拒绝。怎么玩/新人/入门用mode=intro。追问上一知识主题（如那LUCK呢、那国际服呢）填followup=true；新主题false。server默认jp，只有用户明确写出国际服/台服/臺服才用intl，明确同时询问日服和国际服才用common，不能因为机制共通自行填common。追问继承有效主题范围，当前明确条件优先。未指定且无继承的version/date填JSON null，不能猜测。',
        obj({'server':enum(('jp','intl','common')),'version':{'type':['string','null'],'maxLength':40},
             'date':{'type':['string','null'],'maxLength':10},'followup':{'type':'boolean'},
             'mode':enum(('intro','explain','compare','calculation'))},('server','version','date')),'knowledge',('jp','intl')),
})


def check_schema(value,schema):
    if 'anyOf' in schema:
        for candidate in schema['anyOf']:
            try: check_schema(value,candidate);return
            except ModelError: pass
        raise ModelError('invalid_argument')
    types=schema['type'];types=types if isinstance(types,list) else [types]
    kind='null' if value is None else 'boolean' if type(value) is bool else 'integer' if type(value) is int else 'number' if type(value) is float else 'string' if type(value) is str else 'array' if type(value) is list else 'object' if type(value) is dict else 'invalid'
    require(kind in types or kind=='integer' and 'number' in types,'invalid_argument')
    require('enum' not in schema or value in schema['enum'],'invalid_argument')
    if kind=='object':
        require(not set(value)-set(schema['properties']) and set(schema['required'])<=set(value),'invalid_argument')
        for key,item in value.items(): check_schema(item,schema['properties'][key])
    elif kind=='array':
        require(schema.get('minItems',0)<=len(value)<=schema['maxItems'],'invalid_argument')
        for item in value: check_schema(item,schema['items'])
    elif kind=='string': require(len(value)<=schema.get('maxLength',100),'invalid_argument')
    elif kind in ('integer','number'):
        require(schema.get('minimum',-10**15)<=value<=schema.get('maximum',10**15),'invalid_argument')


def validate_call(call,registry=None):
    tool=(TOOLS if registry is None else registry).get(call.name)
    require(tool is not None,'tool_unregistered')
    try:
        args=decode_json(call.arguments)
        check_schema(args,tool.schema)
    except (ValueError,UnicodeError,RecursionError):
        raise ModelError('tool_arguments_invalid') from None
    return tool,args


_SCOPE_DATE = re.compile(r'(?<!\d)\d{4}\s*(?:[-/]\s*\d+\s*[-/]\s*\d+|年\s*\d+\s*月\s*\d+\s*[日号號])')
_JP_SERVER = r'(?:日服|(?a:\bjp\b))'
_INTL_SERVER = r'(?:国际服|國際服|台服|臺服|(?a:\bintl\b))'
_OTHER_SERVER = r'(?:港服|韩服|美服|欧服|(?a:\b(?:tw|hk|kr|en)\b))'
_SERVER_TERM = rf'(?:{_JP_SERVER}|{_INTL_SERVER}|{_OTHER_SERVER})'
_ASK_TARGET = r'(?:(?:我|本人)?(?:(?:问|指|说)的是|(?:想|要)问)|(?:我|本人)问)'
_QUERY_TARGET = re.compile(rf'{_ASK_TARGET}\s*(?P<region>{_SERVER_TERM})', re.I)
# A bare copula can affirm a region only as the second half of a correction.
_DENIED_PAIR = re.compile(
    rf'(?<!是)(?:不是|并非)\s*{_SERVER_TERM}\s*[，,。；;：:]?\s*'
    rf'(?:而?是|{_ASK_TARGET})\s*(?P<region>{_SERVER_TERM})', re.I)
_BOTH = (r'(?:(?:[这這那]?[两兩][个個]?|各[个個]?)(?:服[务務]器|伺服器|[区區]服|服(?![务務装裝]))|'
         r'[双雙]服(?![务務装裝]))')
_DENIED_BOTH = re.compile(rf'(?:不(?:想|要|用|必)?|[别別])(?:再)?(?:[比对對][较較比]|查|算|看|[问問])?\s*{_BOTH}')
_COMPARE_PAIR = re.compile(
    rf'(?P<negated>(?:不(?:想|要|用|必)?|别)(?:再)?)?(?:比较|对比)\s*{_BOTH}|{_BOTH}(?:有(?:什么)?区别|一样吗)')


def _affirmed_scope(pair):
    # An explicit comparison in the next clause can refer back to the named pair.
    tail = pair.string[pair.end():].lstrip(' \t\r\n，,。；;：:')
    clause = re.split(r'[,，。;；!?！？\n]', tail, maxsplit=1)[0]
    comparison = _COMPARE_PAIR.search(clause)
    return pair[0] if comparison and not comparison['negated'] else pair['region']


def _supported_server(text):
    jp=bool(re.search(_JP_SERVER,text,re.I))
    intl=bool(re.search(_INTL_SERVER,text,re.I))
    return 'common' if jp and intl else 'intl' if intl else 'jp' if jp else None


def _separate_dates(question):
    return _SCOPE_DATE.sub(r' \g<0> ', question)


def requested_server(question):
    question = _DENIED_PAIR.sub(_affirmed_scope, _separate_dates(question))
    require(not re.search(_OTHER_SERVER,question,re.I),'knowledge_server_unsupported')
    # An explicitly forbidden substitute is not a requested second region.
    region_question=re.sub(rf'(?:不能|不要|不可|别)用\s*(?:{_JP_SERVER}|{_INTL_SERVER})\s*'
                           r'(?:资料|公告)?(?:代替|替代)', '', question, flags=re.I)
    # A comparison may leave both region names implicit. A named choice
    # (including a correction) takes precedence over shorthand.
    target = _supported_server(region_question)
    if not target and re.search(_BOTH, _DENIED_BOTH.sub('', region_question)):
        return 'common'
    return target


_PLAY_SERVER = re.compile(
    r'(?P<speaker>(?:我(?:的)?|他(?:的)?|她(?:的)?)?(?:朋友|同学|室友)|我|本人|他|她)'
    r'(?P<when>平时|主要|一直|现在)?(?:玩的是|在玩|玩|在|是)\s*'
    rf'(?P<region>{_SERVER_TERM})'
    r'(?:的?玩家)?(?=\s*(?:[，,。；;！!？?、]|\n|$))', re.I)


def chat_query_question(question):
    """Separate the player's or a friend's background from the requested server."""
    return _PLAY_SERVER.sub('', question).strip()


def personal_play_server(question):
    statement = _PLAY_SERVER.fullmatch(question.strip(' \t\r\n，,。！!'))
    if statement and statement['speaker'] in ('我', '本人') and statement['when'] in (None,'现在'):
        return _supported_server(statement['region'])
    return None


def knowledge_server_correction(question):
    """A correction to the preceding lookup, with an optional dependent follow-up."""
    lead = re.match(r'^[\s啊哦噢诶哎，,。！!]*(?:(?:我|你)?(?:刚才|刚刚|前面)?'
                    r'(?:说错|弄错|搞错|记错|说反|搞反)(?:了|啦)?|不对|更正一下|纠正一下)'
                    r'[\s，,。；;：:！!]*(?:其实)?', question)
    clause = question[lead.end():] if lead else question.strip()
    declaration = _PLAY_SERVER.match(clause)
    if not (lead and declaration and declaration['speaker'] in ('我', '本人')):
        if declaration:
            clause = clause[declaration.end():].lstrip(' \t\r\n，,。；;！!')
        declaration = _DENIED_PAIR.match(clause) or _QUERY_TARGET.match(clause)
        if not declaration:
            return None
    tail = clause[declaration.end():].strip(' \t\r\n，,。；;：:！!？?')
    # Inherit a topic only when the entire follow-up can be read without a new subject.
    tail = re.sub(r'^(?:那(?:么)?|所以)?(?:我|本人)(?:还|也)?(?:想|要)问[\s，,：:]*', '', tail)
    if tail and not re.fullmatch(
            r'(?:那(?:么)?|所以)?(?:我|这样|这种情况|刚才那(?:个|条))?(?:也|还|仍然|同样)?'
            r'(?:算(?:不算|数)?|适用|一样|相同|可以|行|怎么算|怎么办)(?:吗|呢|么)?', tail):
        return None
    return _supported_server(declaration['region'])


def chat_background_only(question, scoped):
    """A personal background must not override any remaining server condition."""
    return (scoped != question and not re.search(
        rf'{_SERVER_TERM}|{_BOTH}',_separate_dates(scoped),re.I))


def scope_mentions(question):
    dates=[]
    for token in _SCOPE_DATE.findall(question):
        year,month,day=re.findall(r'\d+',token)
        if ('-' in token and '/' in token) or len(month)>2 or len(day)>2:
            dates.append(token)
        else:
            dates.append(f'{int(year):04d}-{int(month):02d}-{int(day):02d}')
    versions=[next(value for value in match if value) for match in re.findall(
        # CJK text and "v" are both word characters in a Unicode regex.
        # Keep a two-part version explicit without inventing a patch value.
        r'(?:版本\s*|(?<![a-z0-9_])v\s*)(\d+\.\d+(?:\.\d+)?)(?![\d.])|'
        r'(?<![\d.])(\d+\.\d+(?:\.\d+)?)(?=\s*(?:版|(?:[这這那]次)?更新))|'
        r'(?<![\d.])(\d+\.\d+\.\d+)(?![\d.])',question,re.I)]
    return dates,versions


def scope_for(question,args,previous=None,*,reset_on_server_change=False,pending_server=None,default_version=None):
    server=requested_server(question) or pending_server or (previous.server if previous else 'jp')
    # Losing a previously earned score is a question about existing progress.
    # Keep every other historical qualifier, including a second one in the same turn.
    history_text = re.sub(r'以前(?=(?:打[出到]来?|拿到|取得)?的\s*(?:ap\+?|fc|全[连連]|成[绩績])'
                          r'(?![a-z])\s*(?:也|都|会|被|给|再)*(?:收回|[没沒]收|清空|清零|扣[掉回]|[删刪]掉|作[废廢]))',
                          '', question, flags=re.I)
    historical = re.search(r'历史|以前|旧版',history_text)
    require(args['server']==server,'query_server_mismatch')
    dates,versions=scope_mentions(question)
    reset=bool(dates or versions or re.search(r'当前|现在|現時|目前',question)
               or reset_on_server_change and previous and server!=previous.server)
    if (default_version is not None and args['version']==default_version and not dates and not versions
            and not (previous and not reset and (previous.version or previous.date))
            and not historical):
        # Echoing deployment context is not an explicit user version request.
        args={**args,'version':None}
    for key,explicit in (('version',versions),('date',dates)):
        inherited=getattr(previous,key) if previous and not reset else None
        cross_inherited=(getattr(previous,key) if previous and reset_on_server_change and server!=previous.server
                         and not dates and not versions and not re.search(r'当前|现在|現時|目前',question) else None)
        if args[key] is not None:
            require(args[key] in explicit or args[key]==inherited or args[key]==cross_inherited or
                    key=='version' and args[key] in question,'query_'+key+'_mismatch')
        if inherited is not None: require(args[key]==inherited,'query_'+key+'_mismatch')
    # An explicitly historical question must not quietly become a current one.
    require(not dates or len(set(dates))==1 and args['date']==dates[0],'query_date_mismatch')
    require(not versions or len(set(versions))==1 and args['version']==versions[0],'query_version_mismatch')
    require(not historical or args['version'] is not None or args['date'] is not None,'knowledge_scope_ambiguous')
    return KnowledgeScope(server=server,version=args['version'],date=args['date'])


def meta_questions(question):
    # Only split a complete reaction followed by an explicit new question.
    # Region, difficulty and filters on a ranking clause stay with that clause.
    question=re.sub(
        r'^(?:(?:taki(?![a-z0-9_])|立希)[\s，,：:]*)?'
        r'(?:(?:这张图|这条引用|这段话|这句话)?(?:你)?(?:怎么看|怎么想|怎么评价)|(?:这段话|这句话|这)?什么意思)'
        r'[呢啊呀嘛]?[？?！!。；;]\s*(?:另外|另问|还有个问题)[\s，,：:]*', '', question, flags=re.I)
    # One logical call may return two opposite rankings over identical explicit conditions.
    if '最短' in question and '最长' in question:
        return tuple(re.sub(r'和|以及|、',' ',question.replace(other,'')) for other in ('最长','最短'))
    return (question,)


def grounded_meta(question,args,repository):
    questions=meta_questions(question)
    require(len(args['queries'])==len(questions),'invalid_argument')
    try:
        expected=tuple(parse_meta_question(q,repository) for q in questions)
        specs=tuple(MetaQuerySpec.from_dict(value) for value in args['queries'])
    except MetaError as exc: raise ModelError(exc.status) from None
    require(all(expected) and specs==expected,'invalid_argument')
    return specs


@dataclass(frozen=True)
class ToolOutput:
    texts: tuple[str,...]
    results: tuple
    status: str | None = None


def execute(tool,args,question,repository,*,entity_evidence:tuple[EntityEvidence,...]=()):
    question=re.sub(r'^(?:请|帮我)?(?:解释|分析)(?:一下)?[\s，,：:]*','',question).strip()
    question=re.sub(r'[，,\s]*(?:并|再|然后)(?:解释|分析)(?:一下)?[。！!]*$','',question).strip()
    calendar=information_command(question,repository) if tool.kind=='info' and args['kind'] in ('event','gacha') else None
    current_event=bool(calendar and calendar.startswith('/查活动 ') and calendar.split()[-1] in {'当前','日程','日程开始','下期'})
    if tool.servers==('jp',) and not current_event:
        require(not re.search(r'国际服|國際服|台服|臺服|港服|韩服|美服|欧服|\b(?:intl|tw|hk|kr|en)\b',question,re.I),'query_server_unsupported')
    if tool.kind in CAPABILITIES:
        capability=CAPABILITIES[tool.kind]
        if tool.kind=='chart.get':
            # The legacy validator grounds entities but does not compare chart
            # difficulty. Native calls must not omit, invent or replace it.
            conditions=question.replace(args.get('query',''),' ') if args.get('query') else question
            evidence=extract_song_conditions(conditions)
            require(not evidence.difficulty_conflict,'query_difficulty_ambiguous')
            require(args.get('difficulty','')==evidence.difficulty,'query_difficulty_mismatch')
        validated=validate_capability_action({'action':'call_tool','capability':tool.kind,'arguments':args},
                                            capability,question,repository,allow_empty_subject=True,
                                            entity_evidence=entity_evidence)
        if validated.spec is None or validated.code!=OutcomeCode.SUCCESS:
            if validated.code not in (OutcomeCode.UNKNOWN_ENTITY,OutcomeCode.AMBIGUOUS):
                raise ModelError('invalid_argument')
            return ToolOutput((message_for(validated.code),),(None,),validated.code.value)
        result=capability.executor(validated.spec,repository)
        return ToolOutput((answer_for(validated.spec,repository,result=result),),(result,))
    if tool.kind=='meta':
        specs=grounded_meta(question,args,repository)
        results=tuple(QueryResult(QuerySpec('song_meta',meta_request=s),meta=r) for s,r in zip(specs,execute_many(specs,repository)))
        return ToolOutput(tuple(answer_for(r.spec,repository,result=r) for r in results),results)
    if tool.kind in ('field','cutoff'):
        spec=parse_field_question(question,repository) if tool.kind=='field' else parse_natural_cutoff(question)
        require(spec is not None and not isinstance(spec,str),'invalid_argument')
        if tool.kind=='cutoff': spec=QuerySpec('event_cutoff',cutoff_request=spec)
        result=resolve_query(spec,repository)
        status = result.cutoff.status if tool.kind == 'cutoff' else None
        return ToolOutput((answer_for(spec,repository,result=result),),(result,),
                          'ok' if status == 'success' else status)
    require(tool.kind=='info','tool_unregistered')
    kind,query=args['kind'],args['query'].strip()
    require(not re.search(r'[\r\n\\/;`]|https?:|<@',query,re.I),'tool_arguments_invalid')
    heads={'character':'/查角色','event':'/查活动','gacha':'/查卡池','help':'/帮助','status':'/状态'}
    # Calendar modes are grounded by the same complete-utterance parser used by
    # local queries. A word anywhere in the question must not authorize dropping
    # a historical date, named event, explicit region or another requested object.
    modes={'当前','最近','这期','本期','这次','现在','历史','列表','日程','日程开始','下期','下一期'}
    tokens=query.split()
    if kind in ('event','gacha') and (current_event or not tokens or tokens[-1] in modes):
        grounded=calendar
        require(bool(grounded) and grounded.split()[0]==heads[kind],'query_entity_mismatch')
        expected=grounded.split()[1:]
        expected_mode=expected[-1] if expected else ''
        mode=tokens[-1] if tokens else ''
        require(mode==expected_mode or expected_mode in ('当前','日程','日程开始') and mode in ('','当前','最近','这期','本期','这次','现在')
                or expected_mode=='下期' and mode=='下一期',
                'query_entity_mismatch')
        if len(tokens)>1:
            from ..query.activity_query import CALENDAR_SERVERS
            aliases = CALENDAR_SERVERS if expected_mode in {'日程','日程开始','下期'} else REGION_ALIASES
            require(len(tokens)==2 and tokens[0].casefold() in aliases,'query_entity_mismatch')
            expected_server=aliases.get(expected[0].casefold(),'jp') if len(expected)>1 else 'jp'
            require(aliases[tokens[0].casefold()]==expected_server,'query_entity_mismatch')
        query=' '.join(expected)  # Preserve the user's region even if the model omitted it.
    else:
        require(not query or query in question,'query_entity_mismatch')
    require(kind not in ('help','status') or not query,'tool_arguments_invalid')
    command=heads[kind]+' '+query
    result=resolve_command(command,repository,calendar_lookup=bool(current_event))
    text=handle_command(command,repository,resolved=result)
    require(bool(text),'invalid_argument')
    return ToolOutput((text,),(result,))
