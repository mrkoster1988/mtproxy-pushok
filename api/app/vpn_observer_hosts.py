"""Strict, secret-minimal projection of Shop observer host management.

Host control is distinct from the probe credentials and traffic evidence. This
module never projects local paths, assignment contents, bearer hashes or raw
host diagnostics into the cabinet.
"""
import re
import unicodedata
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TAG = re.compile(r'v(?:0|[1-9][0-9]{0,5})\.[0-9]{3}')
LOCAL_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,31}')
SLOT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
IDENTITY = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}')
HASH = re.compile(r'[0-9a-f]{64}')
COMMIT = re.compile(r'[0-9a-f]{40}')
PLAN_TOKEN = re.compile(r'[A-Za-z0-9_-]+={0,2}')
RELEASE_URL = 'https://github.com/mrkoster1988/Shop-VPN-/releases/tag/'
PLAN_ACTION = 'observer_host_plan'
ACTIONS = frozenset(('observer_host_enroll', 'observer_host_revoke',
                     'observer_host_jobs', 'observer_host_cancel', 'observer_host_batch_cancel'))
ROLLOUT_ACTIONS = frozenset((PLAN_ACTION, 'observer_host_batch_cancel'))
ERRORS = frozenset('wg_observer_host_' + suffix for suffix in (
    'invalid', 'missing', 'changed', 'inactive', 'stale', 'busy',
    'binding_changed', 'ownership_conflict', 'request_conflict',
    'receipt_unavailable', 'job_missing', 'already_delivered', 'poll_rejected', 'upgrade_required',
    'rollout_upgrade_required', 'plan_invalid', 'plan_expired', 'plan_changed', 'plan_not_ready',
    'release_unavailable', 'release_invalid', 'release_rate_limited', 'batch_missing', 'batch_changed'))
RESULT_CODES = frozenset((
    'local_configuration_invalid', 'installation_changed', 'assignment_changed',
    'release_unavailable', 'release_invalid', 'downgrade_refused', 'install_failed',
    'upgrade_failed', 'recovery_failed', 'operation_interrupted',
    'result_unconfirmed', 'agent_error'))
JOB_STATES = frozenset(('queued', 'delivered', 'succeeded', 'failed', 'interrupted',
                        'cancelled', 'unconfirmed'))
BATCH_STATES = frozenset(('active', 'paused', 'finished'))
STOP_REASONS = frozenset(('failed', 'interrupted', 'unconfirmed', 'cancelled',
                          'host_revoked', 'generation_changed'))
SETUP_INPUTS = ('token_file', 'state_file', 'installations')
SETUP_INSTRUCTIONS = (
    'Сохраните ключ агента в отдельном приватном файле на хосте наблюдения.',
    'Укажите локальные пути token_file и state_file и подготовленные установки.',
    'Для каждой установки используйте её существующую конфигурацию наблюдателя; секреты остаются на хосте.',
    'Установите службу агента из проверенного выпуска Shop по инструкции WG-OBSERVER-HOSTS.md.',
    'Доступность агента и выполнение задания не подтверждают трафик WireGuard.',
)


def _uuid(value):
    if not isinstance(value, str):
        raise ValueError('host_identity')
    parsed = str(UUID(value))
    if parsed != value:
        raise ValueError('host_identity')
    return parsed


def _positive(value):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError('host_integer')
    return value


def _date(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def _plain(value, maximum=80):
    if not isinstance(value, str) or len(value) > maximum:
        return ''
    return value if not any(unicodedata.category(ch).startswith('C') for ch in value) else ''


def _match(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError('host_field')
    return value


def _code(value):
    return None if value is None else value if isinstance(value, str) and value in RESULT_CODES else 'agent_error'


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class HostId(Input):
    id: str = Field(min_length=36, max_length=36)
    version: int = Field(ge=1, le=2**63 - 1)

    _id = field_validator('id')(_uuid)


class Enroll(Input):
    name: str = Field(min_length=1, max_length=80)
    id: str | None = Field(default=None, min_length=36, max_length=36)
    version: int | None = Field(default=None, ge=1, le=2**63 - 1)

    @field_validator('name')
    @classmethod
    def plain_name(cls, value):
        if not _plain(value):
            raise ValueError('host_name')
        return value

    @field_validator('id')
    @classmethod
    def identity(cls, value):
        return None if value is None else _uuid(value)

    @model_validator(mode='after')
    def matching_version(self):
        if (self.id is None) != (self.version is None):
            raise ValueError('host_version_required')
        return self


class JobInput(Input):
    installation_id: str = Field(min_length=1, max_length=64, pattern='^' + SLOT_ID.pattern + '$')
    fingerprint: str = Field(min_length=64, max_length=64, pattern='^' + HASH.pattern + '$')
    action: Literal['install', 'upgrade', 'recover']
    release: str | None = Field(default=None, pattern='^' + TAG.pattern + '$')

    @model_validator(mode='after')
    def release_scope(self):
        if (self.action == 'recover') != (self.release is None):
            raise ValueError('host_release_required')
        return self


class Jobs(HostId):
    items: list[JobInput] = Field(min_length=1, max_length=64)
    plan_token: str | None = Field(default=None, min_length=32, max_length=2048,
                                   pattern='^' + PLAN_TOKEN.pattern + '$')

    @model_validator(mode='after')
    def unique_installations(self):
        if len({item.installation_id for item in self.items}) != len(self.items):
            raise ValueError('duplicate_installation')
        if self.plan_token is not None and len({(item.action, item.release) for item in self.items}) != 1:
            raise ValueError('mixed_rollout')
        return self


class Plan(HostId):
    items: list[JobInput] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def homogeneous_installations(self):
        if (len({item.installation_id for item in self.items}) != len(self.items)
                or len({(item.action, item.release) for item in self.items}) != 1):
            raise ValueError('mixed_rollout')
        return self


class Cancel(HostId):
    job_id: str = Field(min_length=36, max_length=36)
    _job = field_validator('job_id')(_uuid)


class BatchCancel(HostId):
    batch_id: str = Field(min_length=36, max_length=36)
    batch_version: int = Field(ge=1, le=2**63 - 1)
    _batch = field_validator('batch_id')(_uuid)


SCHEMAS = {'observer_host_enroll': Enroll, 'observer_host_revoke': HostId,
           'observer_host_jobs': Jobs, 'observer_host_cancel': Cancel,
           'observer_host_batch_cancel': BatchCancel}


def release_check(value, tag):
    if tag is None:
        if value is not None:
            raise ValueError('recovery_catalogue')
        return None
    if not isinstance(value, dict) or value.get('tag') != tag:
        raise ValueError('release_identity')
    published, checked = _positive(value.get('published_at')), _positive(value.get('checked_at'))
    if published > checked or value.get('url') != RELEASE_URL + tag:
        raise ValueError('release_evidence')
    return {'tag': _match(tag, TAG), 'commit': _match(value.get('commit'), COMMIT),
            'published_at': published, 'checked_at': checked, 'url': RELEASE_URL + tag}


def batch(value):
    if not isinstance(value, dict) or value.get('state') not in BATCH_STATES:
        raise ValueError('host_batch')
    if value.get('action') not in ('install', 'upgrade', 'recover') or value.get('commit_pinned') is not False:
        raise ValueError('host_batch_contract')
    tag = value.get('release')
    if value['action'] == 'recover':
        if tag is not None:
            raise ValueError('host_batch_recovery')
    else:
        tag = _match(tag, TAG)
    ids = value.get('job_ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 64:
        raise ValueError('host_batch_jobs')
    ids = [_uuid(item) for item in ids]
    if len(set(ids)) != len(ids):
        raise ValueError('host_batch_duplicate')
    raw = value.get('counts')
    if not isinstance(raw, dict) or not JOB_STATES <= raw.keys():
        raise ValueError('host_batch_counts')
    counts = {}
    for state in sorted(JOB_STATES):
        count = raw[state]
        if type(count) is not int or not 0 <= count <= 64:
            raise ValueError('host_batch_count')
        counts[state] = count
    if sum(counts.values()) != len(ids):
        raise ValueError('host_batch_total')
    if (value['state'] == 'finished') != (counts['queued'] + counts['delivered'] == 0):
        raise ValueError('host_batch_state')
    reason, stopped = value.get('stop_reason'), value.get('stop_job_id')
    if reason is not None and reason not in STOP_REASONS:
        raise ValueError('host_batch_stop')
    if stopped is not None and _uuid(stopped) not in ids:
        raise ValueError('host_batch_stopped_job')
    if value['state'] == 'paused' and (reason is None or counts['delivered']):
        raise ValueError('host_batch_pause')
    created, updated = _positive(value.get('created')), _positive(value.get('updated'))
    if updated < created:
        raise ValueError('host_batch_dates')
    return {'id': _uuid(value.get('id')), 'generation': _positive(value.get('generation')),
            'version': _positive(value.get('version')), 'state': value['state'],
            'action': value['action'], 'release': tag, 'created': created, 'updated': updated,
            'stop_reason': reason, 'stop_job_id': stopped, 'job_ids': ids, 'counts': counts,
            'release_check': release_check(value.get('release_check'), tag), 'commit_pinned': False}


def plan(value, requested, current):
    if not isinstance(value, dict) or type(value.get('schema_version')) is not int or value['schema_version'] != 1:
        raise ValueError('host_plan_schema')
    if (any(value.get(key) is not True for key in ('read_only', 'stop_on_failure', 'can_start'))
            or value.get('commit_pinned') is not False):
        raise ValueError('host_plan_effects')
    if (_uuid(value.get('host_id')) != requested.get('id')
            or _positive(value.get('host_version')) != requested.get('version')
            or value['host_version'] != current['version']
            or _positive(value.get('host_generation')) != current['generation']):
        raise ValueError('host_plan_identity')
    model = Plan.model_validate(requested)
    expected = [item.model_dump(exclude_none=True) for item in model.items]
    raw = value.get('items')
    if not isinstance(raw, list):
        raise ValueError('host_plan_items')
    items = [JobInput.model_validate(item).model_dump(exclude_none=True) for item in raw]
    if items != expected:
        raise ValueError('host_plan_selection')
    generated, expires = _positive(value.get('generated_at')), _positive(value.get('expires_at'))
    if expires != generated + 180:
        raise ValueError('host_plan_expiry')
    token = _match(value.get('plan_token'), PLAN_TOKEN)
    if not 32 <= len(token) <= 2048:
        raise ValueError('host_plan_token')
    checked = release_check(value.get('release_check'), model.items[0].release)
    return {'schema_version': 1, 'host_id': current['id'], 'host_version': current['version'],
            'host_generation': current['generation'], 'generated_at': generated, 'expires_at': expires,
            'read_only': True, 'stop_on_failure': True, 'can_start': True, 'items': items,
            'release_check': checked, 'commit_pinned': False, 'plan_token': token}


def binding(value, kind):
    if not isinstance(value, dict):
        raise ValueError('host_binding')
    result = {key: _match(value.get(key), IDENTITY) for key in ('server_id', 'probe_id')}
    result.update({key: _positive(value.get(key)) for key in ('server_version', 'generation')})
    if kind == 'endpoint':
        result.update(endpoint_id=_match(value.get('endpoint_id'), IDENTITY),
                      endpoint_version=_positive(value.get('endpoint_version')))
    return result


def installation(value):
    if not isinstance(value, dict) or value.get('kind') not in ('server', 'endpoint'):
        raise ValueError('host_installation')
    status = value.get('status')
    if status not in ('prepared', 'installed', 'recovery_required', 'invalid'):
        raise ValueError('host_installation_status')
    release = value.get('release')
    if release is not None:
        release = _match(release, TAG)
    binding_status = value.get('binding_status')
    if binding_status not in ('current', 'changed', 'revoked', 'missing'):
        raise ValueError('host_binding_status')
    return {'id': _match(value.get('id'), SLOT_ID), 'kind': value['kind'],
            'name': _match(value.get('name'), LOCAL_ID),
            'binding': binding(value.get('binding'), value['kind']),
            'fingerprint': _match(value.get('fingerprint'), HASH),
            'status': status, 'release': release,
            'timer_enabled': value.get('timer_enabled') if type(value.get('timer_enabled')) is bool else None,
            'timer_active': value.get('timer_active') if type(value.get('timer_active')) is bool else None,
            'error_code': _code(value.get('error_code')), 'reported_at': _date(value.get('reported_at')),
            'binding_status': binding_status}


def job(value):
    if not isinstance(value, dict) or value.get('action') not in ('install', 'upgrade', 'recover'):
        raise ValueError('host_job')
    if value.get('state') not in JOB_STATES:
        raise ValueError('host_job_state')
    release = value.get('release')
    if value['action'] == 'recover':
        if release is not None:
            raise ValueError('host_recovery_release')
    else:
        release = _match(release, TAG)
    return {'id': _uuid(value.get('id')),
            'installation_id': _match(value.get('installation_id'), SLOT_ID),
            'action': value['action'], 'release': release, 'state': value['state'],
            'error_code': _code(value.get('error_code')),
            'created': _date(value.get('created')), 'updated': _date(value.get('updated'))}


def host(value, *, require_batches=False):
    if not isinstance(value, dict) or value.get('status') not in ('active', 'revoked'):
        raise ValueError('host_status')
    installations, jobs = value.get('installations'), value.get('jobs')
    if not isinstance(installations, list) or not isinstance(jobs, list) or len(jobs) > 100:
        raise ValueError('host_inventory')
    rows, history = [installation(row) for row in installations], [job(row) for row in jobs]
    if len({row['id'] for row in rows}) != len(rows) or len({row['id'] for row in history}) != len(history):
        raise ValueError('host_duplicate_identity')
    raw_batches = value.get('batches', None if require_batches else [])
    if not isinstance(raw_batches, list) or len(raw_batches) > 100:
        raise ValueError('host_batches')
    batches = [batch(row) for row in raw_batches]
    if len({row['id'] for row in batches}) != len(batches):
        raise ValueError('host_batch_identity')
    return {'id': _uuid(value.get('id')), 'name': _plain(value.get('name')),
            'version': _positive(value.get('version')), 'generation': _positive(value.get('generation')),
            'status': value['status'], 'last_seen': _date(value.get('last_seen')),
            'online': value.get('online') is True and value['status'] == 'active',
            'installations': rows, 'jobs': history, 'batches': batches}


def snapshot(value, *, require_batches=False):
    if not isinstance(value, list):
        raise ValueError('observer_hosts')
    rows = [host(row, require_batches=require_batches) for row in value]
    if len({row['id'] for row in rows}) != len(rows):
        raise ValueError('duplicate_hosts')
    return rows


def setup(value, current, bridge_url):
    if (not isinstance(value, dict) or type(value.get('schema_version')) is not int
            or value['schema_version'] != 1):
        raise ValueError('host_setup')
    upstream = urlsplit(bridge_url)
    expected = upstream._replace(path=upstream.path.removesuffix('/bridge') + '/observer-hosts/poll').geturl()
    poll = value.get('poll_url')
    parsed = urlsplit(poll) if isinstance(poll, str) else None
    if (parsed is None or parsed.scheme != 'https' or parsed.username or parsed.password
            or parsed.query or parsed.fragment or poll != expected):
        raise ValueError('host_poll_url')
    config = value.get('config_template')
    fields = {'schema_version': 1, 'host_id': current['id'], 'generation': current['generation'],
              'poll_url': poll, 'token_file': '<PRIVATE_HOST_TOKEN_FILE>',
              'state_file': '<PERSISTENT_HOST_STATE_FILE>', 'installations': []}
    if (not isinstance(config, dict) or any(config.get(key) != data for key, data in fields.items())
            or type(config.get('schema_version')) is not int or type(config.get('generation')) is not int):
        raise ValueError('host_setup_binding')
    return {'schema_version': 1, 'poll_url': poll, 'config_template': fields,
            'required_inputs': list(SETUP_INPUTS), 'instructions': list(SETUP_INSTRUCTIONS)}


def project(action, value, requested, bridge_url):
    requested = requested or {}
    reviewed = action in ROLLOUT_ACTIONS or (action == 'observer_host_jobs' and 'plan_token' in requested)
    current = host(value.get('host'), require_batches=reviewed)
    if requested.get('id') is not None and current['id'] != requested['id']:
        raise ValueError('host_response_identity')
    if action == PLAN_ACTION:
        return {'host': current, 'plan': plan(value.get('plan'), requested, current)}
    if action == 'observer_host_enroll':
        registration = value.get('host_enrollment')
        if (current['status'] != 'active' or not isinstance(registration, dict)
                or registration.get('host_id') != current['id']
                or type(registration.get('generation')) is not int
                or registration['generation'] != current['generation']):
            raise ValueError('host_enrollment_binding')
        token = registration.get('token')
        if not isinstance(token, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{32,200}', token):
            raise ValueError('host_enrollment_token')
        return {'host': current, 'host_enrollment': {'host_id': current['id'],
                'generation': current['generation'], 'token': token},
                'host_setup': setup(value.get('host_setup'), current, bridge_url)}
    if action == 'observer_host_revoke':
        return {'host': current}
    if action == 'observer_host_jobs':
        rows = value.get('jobs')
        if not isinstance(rows, list):
            raise ValueError('host_jobs_response')
        jobs = [job(row) for row in rows]
        expected = {row['installation_id']: row for row in requested.get('items', [])}
        if (len(jobs) != len(expected) or len({row['installation_id'] for row in jobs}) != len(jobs)
                or len({row['id'] for row in jobs}) != len(jobs)):
            raise ValueError('host_jobs_count')
        for row in jobs:
            source = expected.get(row['installation_id'])
            if source is None or any(row[key] != source.get(key) for key in ('action', 'release')):
                raise ValueError('host_job_response_binding')
        result = {'host': current, 'jobs': jobs}
        if reviewed:
            current_batch = batch(value.get('batch'))
            if (current_batch['job_ids'] != [row['id'] for row in jobs]
                    or any((row['action'], row['release']) != (current_batch['action'], current_batch['release'])
                           for row in jobs)):
                raise ValueError('host_batch_response_binding')
            result['batch'] = current_batch
        return result
    if action == 'observer_host_cancel':
        current_job = job(value.get('job'))
        if current_job['id'] != requested.get('job_id'):
            raise ValueError('host_cancel_identity')
        return {'host': current, 'job': current_job}
    if action == 'observer_host_batch_cancel':
        current_batch = batch(value.get('batch'))
        if current_batch['id'] != requested.get('batch_id') or current_batch['counts']['queued']:
            raise ValueError('host_batch_cancel_identity')
        return {'host': current, 'batch': current_batch}
    raise ValueError('host_action')
