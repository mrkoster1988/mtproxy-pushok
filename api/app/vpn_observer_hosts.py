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

TAG = re.compile(r'v(?:0|[1-9][0-9]{0,5})\.(?:[0-9]{3}|(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5}))')
LOCAL_ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,31}')
SLOT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
IDENTITY = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}')
HASH = re.compile(r'[0-9a-f]{64}')
ACTIONS = frozenset(('observer_host_enroll', 'observer_host_revoke',
                     'observer_host_jobs', 'observer_host_cancel'))
ERRORS = frozenset('wg_observer_host_' + suffix for suffix in (
    'invalid', 'missing', 'changed', 'inactive', 'stale', 'busy',
    'binding_changed', 'ownership_conflict', 'request_conflict',
    'receipt_unavailable', 'job_missing', 'already_delivered', 'poll_rejected', 'upgrade_required'))
RESULT_CODES = frozenset((
    'local_configuration_invalid', 'installation_changed', 'assignment_changed',
    'release_unavailable', 'release_invalid', 'downgrade_refused', 'install_failed',
    'upgrade_failed', 'recovery_failed', 'operation_interrupted',
    'result_unconfirmed', 'agent_error'))
JOB_STATES = frozenset(('queued', 'delivered', 'succeeded', 'failed', 'interrupted',
                        'cancelled', 'unconfirmed'))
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

    @model_validator(mode='after')
    def unique_installations(self):
        if len({item.installation_id for item in self.items}) != len(self.items):
            raise ValueError('duplicate_installation')
        return self


class Cancel(HostId):
    job_id: str = Field(min_length=36, max_length=36)
    _job = field_validator('job_id')(_uuid)


SCHEMAS = {'observer_host_enroll': Enroll, 'observer_host_revoke': HostId,
           'observer_host_jobs': Jobs, 'observer_host_cancel': Cancel}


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


def host(value):
    if not isinstance(value, dict) or value.get('status') not in ('active', 'revoked'):
        raise ValueError('host_status')
    installations, jobs = value.get('installations'), value.get('jobs')
    if not isinstance(installations, list) or not isinstance(jobs, list) or len(jobs) > 100:
        raise ValueError('host_inventory')
    rows, history = [installation(row) for row in installations], [job(row) for row in jobs]
    if len({row['id'] for row in rows}) != len(rows) or len({row['id'] for row in history}) != len(history):
        raise ValueError('host_duplicate_identity')
    return {'id': _uuid(value.get('id')), 'name': _plain(value.get('name')),
            'version': _positive(value.get('version')), 'generation': _positive(value.get('generation')),
            'status': value['status'], 'last_seen': _date(value.get('last_seen')),
            'online': value.get('online') is True and value['status'] == 'active',
            'installations': rows, 'jobs': history}


def snapshot(value):
    if not isinstance(value, list):
        raise ValueError('observer_hosts')
    rows = [host(row) for row in value]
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
    current = host(value.get('host'))
    requested = requested or {}
    if requested.get('id') is not None and current['id'] != requested['id']:
        raise ValueError('host_response_identity')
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
        return {'host': current, 'jobs': jobs}
    if action == 'observer_host_cancel':
        current_job = job(value.get('job'))
        if current_job['id'] != requested.get('job_id'):
            raise ValueError('host_cancel_identity')
        return {'host': current, 'job': current_job}
    raise ValueError('host_action')
