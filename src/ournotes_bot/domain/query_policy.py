# L3: Immutable per-request execution ceiling, copied into preparation threads by asyncio.to_thread.
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ExecutionPolicy:
    natural_query: str = 'model'
    epoch: str = 'internal'
    global_revision: int = 0
    group_revision: int = 0
    haneoka_unpublished: bool = False
    group_region: str | None = None

    def older_than(self, previous):
        return self.epoch == previous.epoch and (self.global_revision < previous.global_revision
                                                or self.group_revision < previous.group_revision)

    @property
    def version(self):
        return dict(epoch=self.epoch, global_revision=self.global_revision, group_revision=self.group_revision)


CURRENT_POLICY = ContextVar('taki_execution_policy', default=ExecutionPolicy())
# Request-scoped state and execution hook; application supplies the trusted permit.
CURRENT_PRIVATE_RESOURCE = ContextVar("taki_private_resource", default=None)


def prepared_resource(url):
    lookup = CURRENT_PRIVATE_RESOURCE.get()
    if lookup is not None and CURRENT_POLICY.get().haneoka_unpublished is True:
        return lookup(url)
    return None


CURRENT_QUERY_SCOPE = ContextVar('taki_query_scope', default=None)
CURRENT_MODEL_START = ContextVar('taki_model_start', default=None)
CURRENT_EXECUTION_CHECK = ContextVar('taki_execution_check', default=None)
CURRENT_CONTENT_DEADLINE = ContextVar('taki_content_deadline', default=None)


@contextmanager
def public_query_access():
    token = CURRENT_POLICY.set(replace(CURRENT_POLICY.get(), haneoka_unpublished=False))
    try:
        yield
    finally:
        CURRENT_POLICY.reset(token)


def continuation_allowed(origin):
    mode = CURRENT_POLICY.get().natural_query
    return mode == 'model' or origin in ('direct','policy') or (mode == 'local' and origin == 'local')
