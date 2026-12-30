"""Read-only режим для демо-аккаунтов.

Демо-пользователь может смотреть кабинеты, ходить по вкладкам и заполнять
формы, но любые изменения на сервере запрещены. Проверка серверная (не
только CSS/JS): middleware стоит после AuthenticationMiddleware и до вьюх,
поэтому прямой POST/curl тоже получает отказ.
"""

from django.contrib import messages
from django.http import HttpResponseForbidden
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

from website.services.demo import is_auth_path
from website.services.demo import is_demo_user
from website.services.demo import release_demo_slot


DEMO_READONLY_MESSAGE = (
    'Демо-режим: можно смотреть разделы и заполнять формы, но изменения '
    'не сохраняются и платные статьи недоступны.'
)
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS', 'TRACE'}


class DemoReadOnlyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        demo = is_demo_user(getattr(request, 'user', None))
        request.is_demo_mode = demo
        if demo and request.method not in SAFE_METHODS:
            path = request.path or ''
            if is_auth_path(path):
                old_demo = request.user
                response = self.get_response(request)
                new_user = getattr(request, 'user', None)
                if (
                    getattr(new_user, 'is_authenticated', False)
                    and getattr(new_user, 'pk', None) != getattr(old_demo, 'pk', None)
                ):
                    release_demo_slot(old_demo)
                return response
            accept = (request.headers.get('Accept') or '').lower()
            is_ajax = (
                request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                or 'application/json' in accept
            )
            if is_ajax:
                return JsonResponse({
                    'success': False,
                    'demo_readonly': True,
                    'error': DEMO_READONLY_MESSAGE,
                }, status=403)
            referer = request.headers.get('Referer') or ''
            if referer and url_has_allowed_host_and_scheme(
                referer,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                messages.warning(request, DEMO_READONLY_MESSAGE)
                return redirect(referer)
            return HttpResponseForbidden(DEMO_READONLY_MESSAGE)
        return self.get_response(request)
