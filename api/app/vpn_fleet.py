"""Role-scoped Mini App access to the authoritative Shop WireGuard fleet.

The browser never receives bridge credentials or stored panel tokens. Fleet writes
are restricted to the same owner/developer flags used for infrastructure secrets.
Shop owns node validation, DNS, provisioning, idempotency and migration execution.
"""
import hmac
import ipaddress
import json
import os
import re
import time
import unicodedata
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import requests
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from .flow_shop_ticket import bridge_key
from .vpn_cabinet import is_staff
from . import vpn_observer_hosts

DOMAIN = b'pushok-wg-fleet-management-v1:'
BRIDGE_URL = 'https://pushok.shop/shop/api/admin/wg-fleet/bridge'
Action = Literal['create', 'update', 'check', 'state', 'drain', 'retry', 'policy',
                 'probe_enroll', 'probe_revoke', 'probe_setup',
                 'observer_host_enroll', 'observer_host_revoke',
                 'observer_host_jobs', 'observer_host_cancel', 'deploy_approve', 'deploy_reject', 'deploy_admit']


def developer(user):
    return bool(user.get('is_owner') or user.get('is_developer'))


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class Endpoint(Input):
    endpoint_ip: str | None = None
    provider: str | None = Field(default=None, max_length=80)
    failure_domain: str | None = Field(default=None, max_length=80)

    @field_validator('provider', 'failure_domain', mode='before')
    @classmethod
    def topology_label(cls, value):
        if value is not None and (not isinstance(value, str) or len(value) > 80
                                  or any(unicodedata.category(char).startswith('C') for char in value)):
            raise ValueError('A plain topology label is required')
        return value

    @field_validator('endpoint_ip')
    @classmethod
    def public_ip(cls, value):
        if not value:
            return None
        address = ipaddress.ip_address(value)
        if not address.is_global or address.is_multicast:
            raise ValueError('A public WireGuard address is required')
        return str(address)


class Settings(Input):
    api: Literal['wgdashboard'] = 'wgdashboard'
    url: str = Field(min_length=8, max_length=500)
    token: SecretStr = Field(min_length=32, max_length=2048)
    configuration: str = Field(min_length=1, max_length=15, pattern=r'^[a-zA-Z0-9_=+.-]+$')
    schedule_expiry: Literal[True] = True
    panel_timezone: str = Field(default='Europe/Moscow', min_length=1, max_length=80)

    @field_validator('url')
    @classmethod
    def panel_url(cls, value):
        parsed = urlsplit(value)
        _ = parsed.port
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError('Panel URL must not contain credentials, query or fragment')
        return value.rstrip('/')


class SettingsPatch(Settings):
    token: SecretStr | None = Field(default=None, min_length=32, max_length=2048)


class Create(Endpoint):
    name: str = Field(min_length=1, max_length=80)
    location: str = Field(default='', max_length=80)
    protocol: Literal['wg'] = 'wg'
    capacity: int = Field(ge=0, le=1000000)
    settings: Settings


class NodeId(Input):
    id: str = Field(min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')


class Update(NodeId, Endpoint):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    location: str | None = Field(default=None, max_length=80)
    capacity: int | None = Field(default=None, ge=0, le=1000000)
    settings: SettingsPatch | None = None


class State(NodeId):
    version: int = Field(ge=1)
    state: Literal['active', 'draining', 'maintenance', 'disabled']


class Drain(NodeId):
    version: int = Field(ge=1)
    deadline_hours: int = Field(ge=1, le=720)
    lost: bool = False
    plan_token: str | None = Field(default=None, min_length=32, max_length=4096,
                                 pattern=r'^[a-zA-Z0-9_-]+=*$')

    @field_validator('plan_token', mode='before')
    @classmethod
    def exact_plan_token(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+=*', value)):
            raise ValueError('An opaque plan token is required')
        return value


class DrainPlan(NodeId):
    version: int = Field(ge=1)
    deadline_hours: int = Field(default=24, ge=1, le=720)
    lost: bool = False


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    payload: dict


class Policy(Input):
    version: int = Field(ge=0)
    enabled: bool
    standby_count: Literal[1] = 1
    standby_separation: Literal['any', 'different_provider', 'different_failure_domain'] | None = None


class ProbeNode(NodeId):
    version: int = Field(ge=1)


class ProbeRevoke(ProbeNode):
    probe_id: str = Field(min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
    generation: int = Field(ge=1)


DEPLOY_ACTIONS = frozenset({'deploy_approve','deploy_reject','deploy_admit'})
DEPLOY_STAGES = frozenset({'running','bootstrap_needs_review','api_key_needs_review',
    'dns_pending','dns_needs_review','public_dns_pending','https_preflight_needs_review',
    'https_needs_review','tls_pending','shop_api_needs_review',
    'awaiting_independent_traffic_acceptance','controller_needs_review','admitted'})


class DeployDecision(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    id: str = Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    version: int = Field(ge=1,le=9007199254740990)
    confirm_ip: str = Field(min_length=7,max_length=15)

    @field_validator('confirm_ip')
    @classmethod
    def public_ipv4(cls,value):
        addr=ipaddress.IPv4Address(value)
        if not addr.is_global or addr.is_multicast or addr.is_reserved or str(addr)!=value:
            raise ValueError('PublicIPv4Required')
        return value


class DeployAdmission(DeployDecision):
    server_version: int = Field(ge=1,le=9007199254740990)
    routing_version: int = Field(ge=1,le=9007199254740990)


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: UUID
    payload: dict


SCHEMAS = {'create': Create, 'update': Update, 'check': NodeId, 'state': State,
           'drain': Drain, 'retry': NodeId, 'policy': Policy,
           'probe_enroll': ProbeNode, 'probe_revoke': ProbeRevoke, 'probe_setup': ProbeNode,
           'deploy_approve':DeployDecision,'deploy_reject':DeployDecision,'deploy_admit':DeployAdmission,
           **vpn_observer_hosts.SCHEMAS}
ERRORS = {
    'wg_fleet_disabled', 'wg_fleet_management_disabled', 'wg_fleet_invalid_input',
    'wg_fleet_changed', 'wg_fleet_version_conflict', 'wg_fleet_node_missing',
    'wg_fleet_operation_missing', 'wg_fleet_node_unavailable', 'wg_fleet_not_ready',
    'wg_fleet_no_capacity', 'wg_fleet_no_reserve', 'wg_fleet_pending_operation',
    'wg_fleet_integration', 'wg_fleet_change_unconfirmed', 'wg_fleet_dns_unavailable',
    'wg_fleet_dns_not_configured', 'wg_fleet_in_use', 'wg_fleet_request_conflict',
    'wg_fleet_validation_failed', 'wg_fleet_traffic_unverified', 'wg_fleet_expiry_required',
    'wg_fleet_unknown_error', 'wg_fleet_role_required', 'wg_fleet_tls_required',
    'wg_fleet_remote_revoke_unconfirmed', 'wg_fleet_peer_preparation_failed',
    'wg_fleet_archived', 'wg_fleet_dns_not_ready', 'wg_fleet_policy_disabled',
    'wg_fleet_observer_changed', 'wg_fleet_observer_inactive',
    'wg_fleet_observer_receipt_unavailable',
    'wg_fleet_plan_changed', 'wg_fleet_plan_expired', 'wg_fleet_plan_invalid',
    'wg_fleet_plan_not_ready',
    'wg_fleet_upgrade_required',
}
ERRORS.update(vpn_observer_hosts.ERRORS)
ERRORS.update({'deploy_offer_changed','deploy_offer_missing','deploy_offer_not_approved','deploy_upgrade_required','deploy_admission_blocked'})
ERROR_ALIASES = {'NoHealthyCapacity': 'wg_fleet_no_capacity',
                 'RemoteRevokeUnconfirmed': 'wg_fleet_remote_revoke_unconfirmed',
                 'PeerPreparationFailed': 'wg_fleet_peer_preparation_failed',
                 'AssignmentChanged': 'wg_fleet_changed',
                 'Сервер не найден': 'wg_fleet_node_missing',
                 'Операция не найдена': 'wg_fleet_operation_missing',
                 'Сервер уже изменён. Обновите список.': 'wg_fleet_changed',
                 'Версия изменилась. Обновите список.': 'wg_fleet_changed',
                 'Настройки сервера изменились во время проверки.': 'wg_fleet_changed',
                 'Управление серверами из Mini App не настроено.': 'wg_fleet_management_disabled',
                 'Управление узлами доступно разработчику.': 'wg_fleet_role_required',
                 'Сервер архивирован. Для новой машины добавьте новый узел.': 'wg_fleet_archived',
                 'Сначала подтвердите DNS WireGuard.': 'wg_fleet_dns_not_ready',
                 'Нужны успешная проверка API и свежая проверка трафика WireGuard.': 'wg_fleet_not_ready',
                 'Сначала завершите перенос и отзыв прежних подключений.': 'wg_fleet_pending_operation',
                 'Для узла нужен WGDashboard с заданием окончания доступа и часовым поясом.': 'wg_fleet_expiry_required',
                 'У узла есть подключения. Для новой машины добавьте отдельный сервер.': 'wg_fleet_in_use',
                 'Изменение IP занятого узла выполняется через добавление и перенос.': 'wg_fleet_in_use',
                 'У узла есть подключения. Используйте перенос.': 'wg_fleet_in_use',
                 'Сначала включите управление пулом WireGuard.': 'wg_fleet_policy_disabled',
                 'Этот request_id уже использован для другого действия.': 'wg_fleet_request_conflict',
                 'Этот request_id уже использован.': 'wg_fleet_request_conflict',
                 'Проверьте поля узла и профиль подключения.': 'wg_fleet_invalid_input'}


def error_code(value, default='wg_fleet_unknown_error'):
    # Never forward a provider response, exception message, token or URL as an error.
    if isinstance(value, str):
        value = ERROR_ALIASES.get(value, value)
    return value if isinstance(value, str) and value in ERRORS else default


def text(value, max_length=150):
    return value[:max_length] if isinstance(value, str) else None


def number(value):
    return value if type(value) in (int, float) and value == value and abs(value) != float('inf') else None


READINESS_BLOCKERS = frozenset({
    'archived', 'operation_pending', 'expiry_unconfigured', 'profile_invalid',
    'api_unchecked', 'api_failed', 'dns_unconfigured', 'dns_pending', 'dns_failed',
    'probe_unregistered', 'probe_never_reported', 'probe_stale',
    'probe_configuration_changed', 'probe_unhealthy', 'probe_revoked',
    'policy_disabled', 'node_inactive', 'assignments_disabled', 'capacity_full', 'load_full',
})
OBSERVER_STATUSES = frozenset({'unregistered', 'never_reported', 'configuration_changed',
                              'stale', 'healthy', 'unhealthy', 'revoked'})
PROBE_FAILURES = frozenset({'namespace_unavailable', 'interface_mismatch', 'peer_mismatch',
    'route_mismatch', 'dns_failed', 'https_failed', 'handshake_missing',
    'handshake_stale', 'traffic_missing', 'metrics_failed', 'probe_failed'})


def positive_integer(value):
    return value if type(value) is int and 0 < value <= 2**63-1 else None


def safe_identity(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', value) else None


SEPARATIONS = frozenset({'any', 'different_provider', 'different_failure_domain'})
CAPABILITIES = ('drain_plan', 'standby_separation', 'topology', 'observer_hosts')
PLAN_COUNTS = ('primary_active', 'primary_pending', 'technical_devices', 'ready_standby',
               'standby_preparing', 'busy_accounts', 'new_slots_needed', 'capacity_shortfall',
               'standby_only_accounts', 'peers_to_revoke')
PLAN_BLOCKERS = frozenset({'policy_disabled', 'source_archived', 'operation_pending',
                         'busy_accounts', 'capacity_shortfall', 'existing_reserve_unavailable'})
PLAN_WARNINGS = frozenset({'peer_preparation_required', 'client_receipt_unknown',
                         'remaining_reserve_unconfirmed', 'standby_separation_unconfirmed',
                         'standby_only_affected', 'remote_revocation_required'})
RESILIENCE_COUNTS = ('subscriptions', 'standby_ready', 'standby_pending',
                     'standby_missing', 'standby_non_independent')


def count_value(value):
    if type(value) is not int or not 0 <= value <= 2**53-1:
        raise ValueError('count')
    return value


def topology(value):
    if value is None:
        return {'provider': '', 'failure_domain': ''}
    if not isinstance(value, dict):
        raise ValueError('topology')
    result = {}
    for key in ('provider', 'failure_domain'):
        label = value.get(key, '')
        if (not isinstance(label, str) or len(label) > 80
                or any(unicodedata.category(char).startswith('C') for char in label)):
            raise ValueError('topology_label')
        result[key] = label.strip()
    return result


def resilience(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('resilience')
    return {key: count_value(value.get(key)) for key in RESILIENCE_COUNTS}


def drain_plan(value, requested):
    if not isinstance(value, dict) or not isinstance(requested, dict):
        raise ValueError('plan')
    if type(value.get('schema_version')) is not int or value['schema_version'] != 1:
        raise ValueError('plan_schema')
    if value.get('read_only') is not True or value.get('capacity_reserved') is not False:
        raise ValueError('plan_effects')
    identity = safe_identity(value.get('source_server_id'))
    version = positive_integer(value.get('source_version'))
    if identity != requested.get('id') or version != requested.get('version'):
        raise ValueError('plan_identity')
    mode = 'lost' if requested.get('lost', False) else 'planned'
    if value.get('mode') != mode or type(value.get('can_start')) is not bool:
        raise ValueError('plan_mode')
    generated = positive_integer(value.get('generated_at'))
    expires = positive_integer(value.get('expires_at'))
    if generated is None or expires is None or not 0 < expires - generated <= 120:
        raise ValueError('plan_time')
    token = value.get('plan_token')
    if not isinstance(token, str) or not 32 <= len(token) <= 4096 or not re.fullmatch(r'[a-zA-Z0-9_-]+=*', token):
        raise ValueError('plan_token')
    if not isinstance(value.get('counts'), dict):
        raise ValueError('plan_counts')
    counts = {key: count_value(value['counts'].get(key)) for key in PLAN_COUNTS}
    if not isinstance(value.get('blockers'), list) or len(value['blockers']) > len(PLAN_BLOCKERS):
        raise ValueError('plan_blockers')
    blockers = []
    for item in value['blockers']:
        if not isinstance(item, dict) or not isinstance(item.get('code'), str) or item['code'] not in PLAN_BLOCKERS:
            raise ValueError('plan_blocker')
        blockers.append({'code': item['code'], 'count': count_value(item.get('count'))})
    if value['can_start'] != (not blockers):
        raise ValueError('plan_readiness')
    warnings = value.get('warnings')
    if (not isinstance(warnings, list) or len(warnings) > len(PLAN_WARNINGS)
            or any(not isinstance(code, str) or code not in PLAN_WARNINGS for code in warnings)):
        raise ValueError('plan_warnings')
    if not isinstance(value.get('targets'), list):
        raise ValueError('plan_targets')
    targets, identities = [], set()
    for item in value['targets']:
        if not isinstance(item, dict):
            raise ValueError('plan_target')
        target_id = safe_identity(item.get('id'))
        name = item.get('name')
        if target_id is None or target_id == identity or target_id in identities or not isinstance(name, str) or len(name) > 80:
            raise ValueError('plan_target_identity')
        identities.add(target_id)
        target = {key: count_value(item.get(key)) for key in
                  ('current_used', 'capacity', 'existing_reservations', 'new_reservations')}
        free = item.get('free_after')
        if (target['capacity'] == 0) != (free is None):
            raise ValueError('plan_capacity')
        target.update(id=target_id, name=name, free_after=None if free is None else count_value(free))
        targets.append(target)
    return {'schema_version': 1, 'source_server_id': identity, 'source_version': version,
            'policy_version': count_value(value.get('policy_version')), 'generated_at': generated,
            'expires_at': expires, 'read_only': True, 'capacity_reserved': False, 'mode': mode,
            'deadline': count_value(value.get('deadline')), 'can_start': value['can_start'],
            'counts': counts, 'targets': targets, 'blockers': blockers,
            'warnings': list(dict.fromkeys(warnings)), 'plan_token': token}


def readiness(value):
    if not isinstance(value, dict):
        return None
    def blockers(name):
        items = value.get(name)
        if not isinstance(items, list) or len(items) > 32:
            return ['unknown']
        return list(dict.fromkeys(item if isinstance(item, str) and item in READINESS_BLOCKERS
                                  else 'unknown' for item in items))
    activation, allocation = blockers('activation_blockers'), blockers('allocation_blockers')
    can_activate = value.get('can_activate') is True and not activation
    return {'can_activate': can_activate,
            'eligible_for_new': can_activate and value.get('eligible_for_new') is True and not allocation,
            'activation_blockers': activation, 'allocation_blockers': allocation,
            'configuration_scope': value.get('configuration_scope') if value.get('configuration_scope') in ('standard', 'guest') else None}


def observer(value):
    if not isinstance(value, dict):
        return None
    status = value.get('status')
    return {'registered': value.get('registered') is True,
            'probe_id': safe_identity(value.get('probe_id')),
            'generation': positive_integer(value.get('generation')),
            'status': status if isinstance(status, str) and status in OBSERVER_STATUSES else 'unknown',
            'failure_code': value.get('failure_code') if isinstance(value.get('failure_code'), str)
                            and value['failure_code'] in PROBE_FAILURES else None,
            **{key: positive_integer(value.get(key)) for key in ('checked_at', 'received_at', 'report_expires_at')}}


def setup(value, requested=None):
    """Project a public template, never an opaque configuration or secret field."""
    if not isinstance(value, dict) or type(value.get('schema_version')) is not int or value['schema_version'] != 1:
        raise ValueError('setup')
    origin = urlsplit(BRIDGE_URL)
    base = origin.path.rsplit('/', 1)[0]
    urls = {}
    for name, endpoint in (('report_url', 'report'), ('assignment_url', 'assignment')):
        raw = value.get(name)
        if not isinstance(raw, str):
            raise ValueError('setup_url')
        parsed = urlsplit(raw)
        if (parsed.scheme != 'https' or parsed.netloc != origin.netloc
                or parsed.path != base + '/probes/' + endpoint or parsed.query or parsed.fragment):
            raise ValueError('setup_url')
        urls[name] = raw
    template = value.get('config_template')
    if not isinstance(template, dict):
        raise ValueError('setup_template')
    identity = {key: safe_identity(template.get(key)) for key in ('server_id', 'probe_id')}
    identity.update({key: positive_integer(template.get(key)) for key in ('server_version', 'generation')})
    if any(item is None for item in identity.values()):
        raise ValueError('setup_identity')
    if requested and any(identity[key] != requested.get(source) for key, source in
                         (('server_id', 'id'), ('server_version', 'version'))):
        raise ValueError('setup_identity')
    if type(template.get('schema_version')) is not int or template['schema_version'] != 1:
        raise ValueError('setup_template')
    if template.get('report_url') != urls['report_url'] or type(template.get('https_status')) is not int or template['https_status'] != 200:
        raise ValueError('setup_template')
    def placeholder(raw):
        if not isinstance(raw, str) or not re.fullmatch(r'<[^<>\r\n]{1,120}>', raw):
            raise ValueError('setup_placeholder')
        return raw
    placeholders = ('namespace', 'interface', 'server_public_key', 'dns_server', 'https_url',
                    'bandwidth_capacity_bps', 'token_file', 'state_file')
    safe = {'schema_version': 1, **identity, 'report_url': urls['report_url'], 'https_status': 200,
            **{key: placeholder(template.get(key)) for key in placeholders}}
    ssh = template.get('metrics_ssh')
    ssh_fields = ('host', 'user', 'private_key_file', 'known_hosts_file', 'interface')
    if not isinstance(ssh, dict) or type(ssh.get('port')) is not int or ssh['port'] != 22:
        raise ValueError('setup_ssh')
    safe['metrics_ssh'] = {'port': 22, **{key: placeholder(ssh.get(key)) for key in ssh_fields}}
    required = value.get('required_inputs')
    allowed_inputs = set(placeholders) | {'metrics_ssh.' + key for key in ssh_fields} | {'metrics_ssh.port'}
    if not isinstance(required, list) or len(required) > 32 or any(not isinstance(item, str) or item not in allowed_inputs for item in required):
        raise ValueError('setup_required_inputs')
    instructions = value.get('instructions')
    if (not isinstance(instructions, list) or len(instructions) > 12
            or any(not isinstance(item, str) or not 1 <= len(item) <= 600
                   or any(ord(character) < 32 or ord(character) == 127 for character in item) for item in instructions)):
        raise ValueError('setup_instructions')
    return {'schema_version': 1, **urls, 'config_template': safe,
            'required_inputs': list(dict.fromkeys(required)), 'instructions': instructions}


def safe_settings(value):
    if not isinstance(value, dict):
        return None
    raw = value.get('url')
    url = None
    if isinstance(raw, str):
        try:
            parsed = urlsplit(raw)
            if parsed.scheme in ('https', 'http') and parsed.hostname:
                # Existing stored URLs are projected without userinfo or query secrets.
                host = parsed.hostname
                if ':' in host:
                    host = '[' + host + ']'
                if parsed.port:
                    host += ':' + str(parsed.port)
                url = urlunsplit((parsed.scheme, host, parsed.path, '', ''))
        except ValueError:
            pass
    return {'api': 'wgdashboard', 'url': url,
            'configuration': text(value.get('configuration'), 15),
            'panel_timezone': text(value.get('panel_timezone'), 80),
            'schedule_expiry': value.get('schedule_expiry') is True,
            'token_configured': value.get('token_configured') is True}


def has_additional_endpoints(value, server_id):
    """Expose only an edit consequence, never the endpoint configuration."""
    if not isinstance(value, list):
        return False
    for item in value:
        if (not isinstance(item, dict) or item.get('is_default') is not False
                or safe_identity(item.get('id')) is None or item['id'] == 'primary'
                or item.get('server_id') != server_id
                or positive_integer(item.get('version')) is None
                or type(item.get('family')) is not int or item['family'] not in (4, 6)
                or type(item.get('port')) is not int or not 1 <= item['port'] <= 65535
                or type(item.get('enabled')) is not bool
                or not isinstance(item.get('address'), str) or '%' in item['address']):
            continue
        try:
            address = ipaddress.ip_address(item['address'])
        except ValueError:
            continue
        if address.version == item['family'] and address.is_global and not address.is_multicast:
            return True
    return False


def node(value, include_settings=False):
    if not isinstance(value, dict) or not isinstance(value.get('id'), str):
        raise ValueError('node')
    result = {key: text(value.get(key)) for key in ('id', 'name', 'location', 'domain', 'endpoint_ip', 'dns_state', 'state', 'health', 'probe_status')}
    result.update({key: number(value.get(key)) for key in (
        'load_score', 'capacity', 'occupied', 'primary_count', 'standby_count', 'version', 'checked_at', 'api_checked_at')})
    result['traffic_verified'] = value.get('traffic_verified') is True
    result['archived'] = value.get('archived') is True
    result['error_code'] = error_code(value.get('error_code')) if value.get('error_code') else None
    result['readiness'] = readiness(value.get('readiness'))
    result['observer'] = observer(value.get('observer'))
    result['topology'] = topology(value.get('topology'))
    result['resilience'] = resilience(value.get('resilience'))
    result['has_additional_endpoints'] = has_additional_endpoints(value.get('endpoints'), value['id'])
    if include_settings:
        result['settings'] = safe_settings(value.get('settings'))
    return result


def operation(value):
    if not isinstance(value, dict) or not isinstance(value.get('id'), str):
        raise ValueError('operation')
    result = {key: text(value.get(key)) for key in ('id', 'source_server_id', 'state')}
    result.update({key: number(value.get(key)) for key in ('total', 'completed', 'failed', 'deadline', 'pending_revocations')})
    result['lost'] = value.get('lost') is True
    result['error'] = error_code(value.get('error')) if value.get('error') else None
    return result


def policy(value):
    if not isinstance(value, dict) or type(value.get('enabled')) is not bool or type(value.get('version')) is not int:
        raise ValueError('policy')
    separation = value.get('standby_separation', 'any')
    if not isinstance(separation, str) or separation not in SEPARATIONS:
        raise ValueError('policy_separation')
    return {'enabled': value['enabled'], 'standby_count': 1, 'version': value['version'],
            'standby_separation': separation}


def capabilities(value):
    value = value if isinstance(value, dict) else {}
    return {key: value.get(key) is True for key in CAPABILITIES}


def deploy_job(value):
    if not isinstance(value,dict):
        raise ValueError('deploy_job')
    decision=DeployDecision.model_validate({'id':value.get('id'),'version':value.get('version'),
                                           'confirm_ip':value.get('ip')})
    result={'id':decision.id,'ip':decision.confirm_ip,'version':decision.version}
    for key in ('name','location'):
        label=value.get(key)
        if (not isinstance(label,str) or len(label)>80 or (key=='name' and not label)
                or any(unicodedata.category(ch).startswith('C') for ch in label)):
            raise ValueError('deploy_label')
        result[key]=label
    for key,pattern in (
        ('image',r'ghcr\.io/wgdashboard/wgdashboard@sha256:[0-9a-f]{64}'),
        ('caddy_image',r'docker\.io/library/caddy@sha256:[0-9a-f]{64}')):
        image=value.get(key)
        if not isinstance(image,str) or not re.fullmatch(pattern,image):
            raise ValueError('deploy_image')
        result[key]=image
    result['capacity']=count_value(value.get('capacity'))
    if result['capacity']>1000000:
        raise ValueError('deploy_capacity')
    for key in ('created','updated'):
        result[key]=count_value(value.get(key))
    result['decision']=value.get('decision')
    result['stage']=value.get('stage')
    if (result['decision'] not in ('pending','approved','rejected')
            or (result['stage'] is not None and
                (not isinstance(result['stage'],str) or result['stage'] not in DEPLOY_STAGES))
            or (result['decision']!='approved' and result['stage'] is not None)):
        raise ValueError('deploy_state')
    if 'admission' in value:
        proof=value['admission']
        if result['stage']!='awaiting_independent_traffic_acceptance' or not isinstance(proof,dict):
            raise ValueError('deploy_admission')
        sid=safe_identity(proof.get('server_id'))
        server_version=positive_integer(proof.get('server_version'))
        routing_version=count_value(proof.get('routing_version'))
        blockers=proof.get('blockers')
        known=READINESS_BLOCKERS|{'deploy_node_changed','deploy_api_stale'}
        if (not sid or server_version is None or routing_version is None
                or type(proof.get('ready')) is not bool or not isinstance(blockers,list)
                or any(not isinstance(code,str) or code not in known for code in blockers)
                or proof['ready']!= (not blockers) or (proof['ready'] and routing_version==0)):
            raise ValueError('deploy_admission')
        result['admission']={'server_id':sid,'server_version':server_version,
                             'routing_version':routing_version,'ready':proof['ready'],'blockers':blockers}
    return result


def project(action, value, include_settings, requested=None):
    if not isinstance(value, dict):
        raise ValueError('response')
    if action == 'snapshot':
        if not isinstance(value.get('nodes'), list) or not isinstance(value.get('operations'), list):
            raise ValueError('snapshot')
        supported = capabilities(value.get('capabilities'))
        hosts = vpn_observer_hosts.snapshot(value.get('observer_hosts')) if supported['observer_hosts'] else []
        result = {'nodes': [node(row, include_settings) for row in value['nodes']],
                  'operations': [operation(row) for row in value['operations']],
                  'policy': policy(value.get('policy')), 'can_manage': include_settings,
                  'capabilities': supported, 'observer_hosts': hosts}
        # Older Shop does not advertise the field: omit it rather than
        # presenting an empty queue as supported.
        if 'deploy_jobs' in value:
            rows=value['deploy_jobs']
            if not isinstance(rows,list) or len(rows)>1000:
                raise ValueError('deploy_jobs')
            jobs=[deploy_job(row) for row in rows]
            if len({job['id'] for job in jobs})!=len(jobs) or len({job['ip'] for job in jobs})!=len(jobs):
                raise ValueError('duplicate_deploy_jobs')
            result['deploy_jobs']=jobs
        return result
    if action in DEPLOY_ACTIONS:
        if not include_settings or not isinstance(requested,dict):
            raise ValueError('developer_only')
        job=deploy_job(value.get('job'))
        expected='rejected' if action=='deploy_reject' else 'approved'
        if (job['id']!=requested.get('id') or job['ip']!=requested.get('confirm_ip')
                or job['decision']!=expected or job['version']<=requested.get('version',0)
                or (action=='deploy_admit' and job['stage']!='admitted')):
            raise ValueError('deploy_decision_mismatch')
        return {'job':job}
    if action in vpn_observer_hosts.ACTIONS:
        if not include_settings:
            raise ValueError('developer_only')
        return vpn_observer_hosts.project(action, value, requested, BRIDGE_URL)
    if action in ('create', 'update', 'check', 'state'):
        return {'node': node(value.get('node'), include_settings)}
    if action in ('drain', 'migration', 'retry'):
        return {'operation': operation(value.get('operation'))}
    if action == 'policy':
        return {'policy': policy(value.get('policy'))}
    if action == 'drain_plan':
        return {'plan': drain_plan(value.get('plan'), requested)}
    if action in ('probe_enroll', 'probe_revoke', 'probe_setup'):
        if not include_settings:
            raise ValueError('developer_only')
        if action == 'probe_setup':
            return {'setup': setup(value.get('setup'), requested)}
        item = node(value.get('node'), True)
        if requested and item['id'] != requested['id']:
            raise ValueError('observer_node')
        if action == 'probe_revoke':
            return {'node': item}
        enrollment = value.get('enrollment')
        current = item.get('observer')
        if not isinstance(enrollment, dict) or not current or not current['registered']:
            raise ValueError('enrollment')
        if positive_integer(item['version']) is None:
            raise ValueError('enrollment_version')
        identity = {'server_id': item['id'], 'server_version': item['version'],
                    'probe_id': current['probe_id'], 'generation': current['generation']}
        if any(enrollment.get(key) != expected or expected is None for key, expected in identity.items()):
            raise ValueError('enrollment_identity')
        token = enrollment.get('token')
        if not isinstance(token, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{32,200}', token):
            raise ValueError('enrollment_token')
        template = setup(value.get('setup'), {'id': item['id'], 'version': item['version']})
        if any(template['config_template'][key] != expected for key, expected in identity.items()):
            raise ValueError('enrollment_setup_identity')
        return {'node': item, 'enrollment': {**identity, 'token': token}, 'setup': template}
    raise ValueError('action')


def _relay(action, user, payload=None, request_id=None):
    data = {'action': action, 'actor': str(user['id']),
            'actor_role': 'developer' if developer(user) else 'admin', 'payload': payload or {}}
    if request_id is not None:
        data['request_id'] = str(request_id)
    body = json.dumps(data, separators=(',', ':'), sort_keys=True, ensure_ascii=False).encode()
    stamp = str(int(time.time()))
    try:
        key = bridge_key(os.environ.get('FLOW_SHOP_BRIDGE_SECRET', ''))
        signature = hmac.digest(key, DOMAIN + stamp.encode() + b':' + body, 'sha256').hex()
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(BRIDGE_URL, data=body,
                headers={'Content-Type': 'application/json', 'X-Pushok-Management': stamp + ':' + signature},
                timeout=(3, 35), allow_redirects=False)
        if response.status_code not in (200, 201, 202):
            if response.status_code in (400, 401, 403, 404, 409, 422, 502, 503):
                try:
                    problem = response.json()
                    detail = problem.get('detail') if isinstance(problem, dict) else None
                    detail = detail.get('code') if isinstance(detail, dict) else detail
                except ValueError:
                    detail = None
                fallback = 'wg_fleet_integration' if response.status_code in (401, 403, 404) else (
                    'wg_fleet_changed' if response.status_code == 409 else
                    'wg_fleet_invalid_input' if response.status_code in (400, 422) else 'wg_fleet_change_unconfirmed')
                raise HTTPException(response.status_code, error_code(detail, fallback))
            raise ValueError('status')
        result = project(action, response.json(), developer(user), payload)
        return JSONResponse(result, status_code=response.status_code,
                            headers={'Cache-Control': 'private, no-store'})
    except (ValueError, requests.RequestException):
        raise HTTPException(503, 'wg_fleet_change_unconfirmed' if request_id else 'wg_fleet_node_unavailable') from None


def relay(action, user, payload=None, request_id=None):
    # Older Shop versions may silently ignore new policy/metadata fields. A
    # signed read must confirm support before sending the intended change.
    # Call the transport directly: the preflight cannot recursively preflight.
    supplied = payload if isinstance(payload, dict) else {}
    required = set()
    if action == 'drain_plan' or (action == 'drain' and 'plan_token' in supplied):
        required.add('drain_plan')
    if action == 'policy' and 'standby_separation' in supplied:
        required.add('standby_separation')
    if action in ('create', 'update') and {'provider', 'failure_domain'} & supplied.keys():
        required.add('topology')
    if action in vpn_observer_hosts.ACTIONS:
        required.add('observer_hosts')
    if action in DEPLOY_ACTIONS:
        observed_snapshot=json.loads(_relay('snapshot',user).body)
        if 'deploy_jobs' not in observed_snapshot:
            raise HTTPException(409,'deploy_upgrade_required')
    if required:
        observed = json.loads(_relay('snapshot', user).body)['capabilities']
        if not all(observed[key] for key in required):
            raise HTTPException(409, 'wg_observer_host_upgrade_required' if action in vpn_observer_hosts.ACTIONS
                                else 'wg_fleet_upgrade_required')
    return _relay(action, user, payload, request_id)


def payload_for(action, data):
    try:
        model = SCHEMAS[action].model_validate(data)
    except ValidationError:
        # Pydantic input errors may contain submitted tokens; return only a safe code.
        raise HTTPException(422, 'wg_fleet_invalid_input') from None
    payload = model.model_dump(exclude_none=True)
    if action in ('create', 'update') and model.settings is not None:
        if model.settings.token is not None:
            payload['settings']['token'] = model.settings.token.get_secret_value()
        else:
            payload['settings'].pop('token', None)
    return payload


def router_for(current_user):
    router = APIRouter(prefix='/api/v1/vpn/fleet')

    @router.get('')
    def snapshot(user=Depends(current_user)):
        if not is_staff(user):
            raise HTTPException(403, 'admin_required')
        return relay('snapshot', user)

    @router.get('/migrations/{operation_id}')
    def migration(operation_id: str, user=Depends(current_user)):
        if not is_staff(user):
            raise HTTPException(403, 'admin_required')
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', operation_id):
            raise HTTPException(422, 'wg_fleet_invalid_input')
        return relay('migration', user, {'id': operation_id})

    @router.post('/drain_plan')
    def preview(data: Any = Body(default=None), user=Depends(current_user)):
        if not is_staff(user):
            raise HTTPException(403, 'admin_required')
        try:
            envelope = PlanRequest.model_validate(data)
            payload = DrainPlan.model_validate(envelope.payload).model_dump()
        except ValidationError:
            raise HTTPException(422, 'wg_fleet_invalid_input') from None
        return relay('drain_plan', user, payload)

    @router.post('/{action}')
    def change(action: Action, data: Any = Body(default=None), user=Depends(current_user)):
        if not developer(user):
            raise HTTPException(403, 'owner_role_required')
        try:
            command = Command.model_validate(data)
        except ValidationError:
            # Envelope diagnostics can also include a submitted panel token.
            raise HTTPException(422, 'wg_fleet_invalid_input') from None
        return relay(action, user, payload_for(action, command.payload), command.request_id)

    return router
