# L3: Strict local wire contracts, including optional fixed abort reasons; no SDK/data access.
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass, asdict, field
from ..domain.chat_images import ImageError,parse_attachments
from ..domain.query_policy import ExecutionPolicy
from ..domain.regions import REGIONS
from .backend_sources import TRANSPORT_PROTOCOL

PROTOCOL = TRANSPORT_PROTOCOL
CAPABILITY = 'qq-query-chat-v6'
WINDOW = 298.0


class ProtocolError(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


def require(condition, code, status=400):
    if not condition:
        raise ProtocolError(code, status)


def identity(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value.strip() == value
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def require_protocol(value):
    require(isinstance(value,dict) and set(value) == {'major','minor'}
            and all(type(value[k]) is int for k in ('major','minor')) and value == PROTOCOL,
            'protocol_version',409)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':'),
                                     sort_keys=isinstance(value, dict)).encode()).hexdigest()


@dataclass(frozen=True)
class Request:
    request_id: str
    instance_id: str
    app_id: str
    platform: str
    kind: str
    conversation_id: str
    user_id: str
    message_id: str
    timestamp_ms: int
    body: str
    capability: str
    gateway_epoch: str
    ingress_seq: int
    policy: ExecutionPolicy = ExecutionPolicy()
    trigger: str = 'command'
    reference: dict | None = None
    interaction: dict | None = None
    quoted_text: str = ''
    sender_name: str = ''
    attachments: tuple = field(default=(),repr=False)
    proactive_id: str = ''
    quote_hint: str | None = None
    quoted_attachments: tuple = field(default=(), repr=False)

    @classmethod
    def parse(cls, value, instance_id, app_id, now, *, reference_profiles=()):
        fields = set(cls.__dataclass_fields__)
        optional={'sender_name','attachments','proactive_id','quoted_text','quote_hint','quoted_attachments'}
        require(isinstance(value,dict) and fields-optional | {'protocol'}<=set(value)<=fields | {'protocol'},'request_shape')
        if 'quote_hint' in value:
            require(value['quote_hint'] in ('image','unknown'),'quote_hint')
        value={**value,'quoted_text':value.get('quoted_text',''),'sender_name':value.get('sender_name',''),
               'proactive_id':value.get('proactive_id',''),'quote_hint':value.get('quote_hint')}
        try:
            value['attachments']=parse_attachments(value.get('attachments'))
            value['quoted_attachments']=parse_attachments(value.get('quoted_attachments'))
        except ImageError as exc:raise ProtocolError(exc.code) from None
        require(isinstance(value['quoted_text'],str) and len(value['quoted_text'].encode())<=4096
                and not any(ord(c)<32 and c not in '\n\r\t' or ord(c)==127 for c in value['quoted_text']),'quoted_text')
        require(value['sender_name']=='' or identity(value['sender_name']),'sender_name')
        require_protocol(value['protocol'])
        require(value['instance_id'] == instance_id and value['app_id'] == app_id, 'instance_mismatch', 403)
        for key in fields - {'timestamp_ms', 'body', 'ingress_seq', 'policy', 'reference', 'interaction','sender_name','attachments','proactive_id','quoted_text','quote_hint','quoted_attachments'}:
            require(identity(value[key]), 'invalid_identity')
        require(value['platform'] == 'qq' and value['kind'] in ('group', 'c2c'), 'conversation_kind')
        require(value['kind'] != 'c2c' or value['conversation_id'] == value['user_id'], 'c2c_identity')
        require(value['capability'] == CAPABILITY, 'capability_profile', 409)
        require(type(value['timestamp_ms']) is int and 0 <= value['timestamp_ms'] < 10**14, 'message_time')
        require(type(value['ingress_seq']) is int and 0 < value['ingress_seq'] < 2**53, 'ingress_seq')
        require(isinstance(value['body'],str) and len(value['body'].encode())<=16384 and (value['body'] or value['attachments']),'body_size')
        require(value['trigger'] in ('command','ask','quoted_reply','button','observation','proactive'), 'trigger')
        if value['trigger']=='proactive':
            import re
            require(value['kind']=='group' and isinstance(value['proactive_id'],str) and re.fullmatch('[a-f0-9]{32}',value['proactive_id']),'proactive_identity')
        else:require(value['proactive_id']=='' and (value['trigger']!='observation' or value['kind']=='group'),'proactive_identity')
        ref, interaction = value['reference'], value['interaction']
        if value['trigger'] == 'quoted_reply' or ref is not None and value['trigger'] in ('observation','proactive'):
            require(isinstance(ref, dict) and set(ref) == {'message_id','adapter_profile_version'}
                    and identity(ref['message_id']) and identity(ref['adapter_profile_version'])
                    and ref['adapter_profile_version'] in reference_profiles
                    and ref['message_id'] != value['message_id'],
                    'reference_profile')
        else:
            require(ref is None, 'reference_shape')
        # No live button profile has been verified; do not accept arbitrary interaction data.
        require(value['trigger'] != 'button' and interaction is None, 'interaction_profile')
        policy = value['policy']
        required = {'natural_query', 'epoch', 'global_revision', 'group_revision'}
        require(isinstance(policy, dict) and required <= set(policy) <= required | {'haneoka_unpublished', 'group_region'}, 'policy_shape')
        if 'group_region' in policy:
            multiline_ask = value['trigger'] == 'ask' and ('\n' in value['body'] or '\r' in value['body'])
            require(value['kind'] == 'group' and (value['trigger'] == 'command' or multiline_ask)
                    and isinstance(policy['group_region'], str) and policy['group_region'] in REGIONS, 'policy_region')
        require(type(policy.get('haneoka_unpublished', False)) is bool, 'policy_value')
        if value['kind'] != 'group' or value['trigger'] in ('observation', 'proactive'):
            policy = {**policy, 'haneoka_unpublished': False}
        require(policy['natural_query'] in ('off','local','model') and identity(policy['epoch']), 'policy_value')
        if value['quoted_attachments']:
            require(value['quote_hint']=='image' and ref is None and value['trigger']=='command'
                    and policy['natural_query']=='model','quoted_image_admission')
        require(all(type(policy[k]) is int and 0 <= policy[k] < 2**53 for k in ('global_revision','group_revision')), 'policy_revision')
        expected = digest([instance_id, app_id, 'qq', value['kind'], value['conversation_id'], value['user_id'], value['message_id']]
                          +([value['proactive_id']] if value['trigger']=='proactive' else []))
        require(value['request_id'] == expected, 'request_identity')
        # Age is checked after dedupe by the coordinator, so retries can read expired facts.
        return cls(**{key: value[key] for key in fields - {'policy'}}, policy=ExecutionPolicy(**policy))

    @property
    def catalog_grant(self):
        if not self.policy.haneoka_unpublished:
            return None
        return (self.gateway_epoch, self.policy.epoch, self.policy.global_revision, self.policy.group_revision)

    @property
    def content_digest(self):
        payload = asdict(self)
        if self.policy.group_region is None:
            payload['policy'].pop('group_region')
        if not self.policy.haneoka_unpublished:
            payload['policy'].pop('haneoka_unpublished')
        return digest({key: value for key, value in payload.items()
                       if key not in ('gateway_epoch', 'ingress_seq')
                       and (key != 'quote_hint' or value is not None)
                       and (key != 'quoted_attachments' or value)})

    @property
    def context_id(self):
        return digest([self.instance_id, self.app_id, self.platform, self.kind, self.conversation_id, self.user_id]
                      +(['proactive',self.proactive_id] if self.trigger=='proactive' else []))

    @property
    def scope(self):
        return {key: getattr(self, key) for key in ('instance_id','app_id','platform','kind','conversation_id')}


def event(value):
    require(isinstance(value, dict), 'event_shape')
    common = {'protocol', 'request_id', 'plan_version', 'gateway_epoch', 'event', 'part_id', 'attempt_id'}
    legacy_ack = value.get('protocol') == {'major':1,'minor':1} and value.get('event') == 'ack'
    if legacy_ack:
        require(all(type(value['protocol'][k]) is int for k in ('major','minor')), 'protocol_version', 409)
        value = {**value, 'allow_context': False}
    else:
        require_protocol(value.get('protocol'))
    kind = value.get('event')
    extra = {'result', 'message_id'} if kind == 'ack' else set()
    if kind == 'aborted' and 'reason' in value:
        require(value['reason'] in ('observation_replaced','candidate_expired','policy_changed',
                'scope_denied','gateway_stopped','gateway_error','delivery_incomplete'), 'abort_reason')
        extra.add('reason')
    if kind == 'ack' and 'allow_context' in value:
        require(type(value['allow_context']) is bool, 'context_permission')
        extra.add('allow_context')
    if kind == 'ack' and 'group_ingress_seq' in value:
        require(type(value['group_ingress_seq']) is int and 0 < value['group_ingress_seq'] < 2**53,'group_ingress_seq')
        extra.add('group_ingress_seq')
    require(kind in ('intent', 'ack', 'upload_failed', 'aborted', 'batch_finished')
            and set(value) == common | extra, 'event_shape')
    require(value['plan_version'] == 1 and type(value['plan_version']) is int, 'plan_version', 409)
    for key in ('request_id', 'gateway_epoch', 'part_id', 'attempt_id'):
        require(identity(value[key]), 'invalid_identity')
    if kind == 'ack':
        require(value['result'] in ('success', 'failure', 'uncertain', 'aborted'), 'receipt_status')
        require(identity(value['message_id']) if value['result'] == 'success' else value['message_id'] is None,
                'receipt_message')
    return value
