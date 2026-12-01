"""Cabinet-scoped projections of Shop observations. No tunnel credentials cross this boundary."""
import hashlib
import hmac
import json
import os
import re
from threading import Lock
import time
from uuid import UUID
from typing import Literal

from pydantic import BaseModel, Field

import psycopg
from psycopg.rows import dict_row
import requests
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from .flow_shop_ticket import bridge_key
from .vpn_geo import location
from .telegram_environment import environment_name

_lock = Lock()
_expires = 0.0
_sample = None


def invalidate():
    global _expires
    with _lock:
        _expires = 0


def observations():
    global _sample, _expires
    with _lock:
        if time.monotonic() < _expires:
            if _sample is None:
                raise HTTPException(503, 'vpn_observations_unavailable')
            return _sample
        try:
            stamp = str(int(time.time()))
            key = bridge_key(os.environ.get('FLOW_SHOP_BRIDGE_SECRET', ''))
            sig = hmac.new(key, ('pushok-vpn-presence-v1:' + stamp).encode(), hashlib.sha256).hexdigest()
            with requests.Session() as client:
                client.trust_env = False
                response = client.get('https://shop.pushok.shop/api/flow/cabinet-presence',
                    headers={'X-Pushok-Presence': stamp + ':' + sig}, timeout=(3, 8), allow_redirects=False)
                if response.status_code != 200:
                    raise ValueError('status')
                data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get('accounts'), dict) or type(data.get('sampled_at')) is not int:
                raise ValueError('schema')
            unlinked = data.get('unlinked_activity', {})
            if not isinstance(unlinked, dict) or any(
                not isinstance(key, str) or not re.fullmatch(r'[1-9][0-9]{0,15}', key)
                or int(key) >= 2**52 or not isinstance(row, dict) for key, row in unlinked.items()
            ):
                raise ValueError('unlinked_activity')
            for subject, account in data['accounts'].items():
                if not isinstance(subject, str) or str(UUID(subject)) != subject or not isinstance(account, dict):
                    raise ValueError('account')
                if account.get('last_seen') is not None and type(account['last_seen']) is not int:
                    raise ValueError('last_seen')
                if account.get('endpoint_ip') is not None and not isinstance(account['endpoint_ip'], str):
                    raise ValueError('endpoint_ip')
        except (ValueError, requests.RequestException):
            _sample, _expires = None, time.monotonic() + 5
            raise HTTPException(503, 'vpn_observations_unavailable') from None
        _sample, _expires = data, time.monotonic() + 20
        return data


def is_staff(user):
    return bool(user.get('is_owner') or user.get('is_developer') or user['role'] == 'admin')


class Change(BaseModel):
    model_config = {'extra': 'forbid'}
    action: Literal['extend', 'shorten', 'limit', 'retry', 'revoke', 'restore', 'expire']
    subscription_id: str = Field(min_length=1, max_length=100)
    request_id: UUID
    before: int = Field(ge=0, strict=True)
    value: int = Field(ge=0, le=365, strict=True)


def change_subscription(actor, subject, change):
    data = {**change.model_dump(mode='json'), 'actor': str(actor), 'subject': str(subject)}
    body = json.dumps(data, separators=(',', ':'), sort_keys=True).encode()
    stamp = str(int(time.time()))
    try:
        key = bridge_key(os.environ.get('FLOW_SHOP_BRIDGE_SECRET', ''))
        sig = hmac.digest(key, b'pushok-cabinet-vpn-management-v1:' + stamp.encode() + b':' + body, 'sha256')
        with requests.Session() as client:
            client.trust_env = False
            response = client.post('https://shop.pushok.shop/api/flow/cabinet-management', data=body,
                headers={'Content-Type':'application/json', 'X-Pushok-Management':stamp + ':' + sig.hex()},
                timeout=(3, 45), allow_redirects=False)
        if response.status_code in (404, 409, 422, 502, 503):
            error = response.json()
            if not isinstance(error, dict):
                raise ValueError('schema')
            detail = error.get('detail')
            if response.status_code == 409 and isinstance(detail, dict) and detail.get('code') == 'vpn_order_issuing':
                order_id = detail.get('order_id')
                if isinstance(order_id, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', order_id):
                    raise HTTPException(409, {'code': 'vpn_order_issuing', 'order_id': order_id})
            known = {'vpn_subscription_missing','vpn_changed','vpn_profiles_in_use','vpn_limit_range','vpn_days_range',
                     'vpn_order_in_progress','vpn_key_rotation','vpn_node_unavailable','vpn_expiry_schedule_required',
                     'vpn_restore_elapsed','vpn_pending_operation','vpn_node_unconfirmed','vpn_change_unconfirmed'}
            # Older Shop releases used Russian descriptions for these validated conflicts.
            reasons = {
                'Есть незавершённый заказ': 'vpn_order_in_progress',
                'Во время удаления появился незавершённый заказ': 'vpn_order_in_progress',
                'Основной WireGuard-ключ перевыпускается': 'vpn_key_rotation',
                'Есть незавершённая операция с дополнительным профилем': 'vpn_key_rotation',
                'Нужен WGDashboard с управлением сроком': 'vpn_expiry_schedule_required',
                'Исходный WGDashboard недоступен': 'vpn_node_unavailable',
                'Не удалось проверить конфигурацию исходного WGDashboard': 'vpn_node_unavailable',
                'Для продления нужен сохранённый': 'vpn_key_missing',
                'Не найден или повреждён сохранённый ключ': 'vpn_key_missing',
                'Новый срок должен быть в будущем': 'vpn_shorten_past',
                'Предыдущее продление': 'vpn_pending_operation',
                'WGDashboard не подтвердил': 'vpn_node_unconfirmed',
                'Панель не подтвердила': 'vpn_node_unconfirmed',
                'Состояние подписки изменилось': 'vpn_changed',
                'Срок подписки изменился': 'vpn_changed',
                'План продления устарел': 'vpn_changed',
            }
            fallback = 'vpn_change_conflict' if response.status_code < 500 else 'vpn_change_unconfirmed'
            code = next((v for k,v in reasons.items() if isinstance(detail,str) and detail.startswith(k)),fallback)
            raise HTTPException(response.status_code,detail if isinstance(detail,str) and detail in known else code)
        if response.status_code != 200 or response.json() != {'ok': True}:
            raise ValueError('unconfirmed')
    except (ValueError, requests.RequestException):
        raise HTTPException(503, 'vpn_change_unconfirmed') from None


def router_for(get_dsn, cabinet_user):
    router = APIRouter(prefix='/api/v1/vpn')

    @router.get('/users/{subject}/messages')
    def messages(subject: UUID, source: Literal['vpn','telegram','support']='vpn',
                 offset: int=Query(0,ge=0,le=2147483600), user=Depends(cabinet_user)):
        if str(subject)!=str(user['id']) and not is_staff(user):
            raise HTTPException(403, 'admin_required')
        if source=='vpn':
            from .vpn_notices import relay
            return relay('history', {'subject':str(subject),'offset':offset})
        from . import recipient_history
        return JSONResponse(recipient_history.read(get_dsn(),subject,source,offset),
                            headers={'Cache-Control':'private, no-store'})

    @router.post('/users/{subject}/management')
    def manage(subject: UUID, change: Change, user=Depends(cabinet_user)):
        if not is_staff(user):
            raise HTTPException(403, 'admin_required')
        try:
            change_subscription(user['id'], subject, change)
        except HTTPException as error:
            if error.detail == 'vpn_restore_elapsed':
                invalidate()
            raise
        invalidate()
        return {'ok': True}

    @router.get('/dashboard')
    def dashboard(user=Depends(cabinet_user)):
        data = observations()
        accounts = data['accounts']
        unlinked = data.get('unlinked_activity', {}) if environment_name() == 'production' else {}

        def subscription(person):
            return accounts.get(str(person['id'])) or unlinked.get(str(person.get('telegram_user_id')))

        own = subscription(user)
        staff = is_staff(user)
        public_fields = ('state', 'expires_at', 'online', 'last_seen', 'received', 'sent', 'device_limit', 'periods','revoked_at','tariff_name','renewal_name','is_premium','plan_notice','first_profile_unissued','last_order_expires_at','grant_expires_at','primary_ready')
        result = {'sampled_at': data['sampled_at'], 'can_manage': staff,
                  'personal': {**{k: own.get(k) for k in public_fields}, 'phone_verified': bool(user.get('phone_verified'))} if own else None}
        if staff:
            ids = [UUID(key) for key in accounts]
            people = []
            telegram_ids = [int(key) for key in unlinked]
            if ids or telegram_ids:
                with psycopg.connect(get_dsn(), row_factory=dict_row) as conn:
                    people = conn.execute("""SELECT id,first_name,last_name,username,telegram_user_id,extract(epoch from created_at) AS registered_at,
                        EXISTS(SELECT 1 FROM verified_profiles v WHERE v.user_id=users.id
                               AND v.phone_verified_at IS NOT NULL AND v.telegram_environment=%s) AS phone_verified
                        FROM users WHERE (id=ANY(%s::uuid[]) OR telegram_user_id=ANY(%s::bigint[]))
                        AND blocked_at IS NULL""", (environment_name(), ids, telegram_ids)).fetchall()
            members = [{'id': str(p['id']), 'name': ' '.join(filter(None, (p['first_name'], p['last_name']))) or 'Участник',
                        'registered_at':float(p['registered_at']) if p.get('registered_at') else None,'username':p.get('username'),'telegram_id':p.get('telegram_user_id'),'phone_verified':bool(p.get('phone_verified')),
                        **{k:row.get(k) for k in (*public_fields,'tunnel_ips','endpoint_ip','endpoint_platform','renewal_version','renewal_plan_id','subscription_id','pending_change','tariff_retry')} } for p in people if (row := subscription(p))]
            for member in members:
                if member['id'] not in accounts:
                    # Management addresses an existing Shop UUID binding.
                    member.pop('subscription_id', None)
                member['country_code'], member['city'] = location(member.get('endpoint_ip'))
            members.sort(key=lambda p: (-(p.get('last_seen') or 0), p['id']))
            result['members'] = members
        return JSONResponse(result, headers={'Cache-Control': 'private, no-store'})

    return router
