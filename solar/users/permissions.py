from rest_framework.throttling import UserRateThrottle, AnonRateThrottle
import logging

logger = logging.getLogger(__name__)

from rest_framework import permissions


def _is_admin(user):
    return bool(
        user
        and user.is_authenticated
        and (user.is_superuser or getattr(user, "is_admin", False))
    )


class IsAppAdmin(permissions.BasePermission):
    """Permite acesso irrestrito a superusers e usuários com is_admin=True."""

    def has_permission(self, request, view):
        return _is_admin(request.user)

class IsStaffOrReadOnlyProtocol(permissions.BasePermission):
    message = "Apenas Administradores e Técnicos podem gerenciar protocolos."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(
            user.is_superuser
            or getattr(user, 'is_admin', False)
            or getattr(user, 'is_tecnico', False)
        )

class CanReadOrEditOwnUser(permissions.BasePermission):
    """
    - Leitura (GET/HEAD/OPTIONS): próprio usuário, admin ou técnico.
    - Escrita (PATCH/PUT/DELETE): próprio usuário ou admin (admin altera qualquer usuário).
    """

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        if _is_admin(request.user):
            return True

        if request.method in permissions.SAFE_METHODS:
            is_tecnico = getattr(request.user, "is_tecnico", False)
            return obj == request.user or is_tecnico

        return obj == request.user


class AuthenticationThrottle(AnonRateThrottle):
    """
    Rate limit para endpoints de autenticação (login, registro)
    Mais restritivo para evitar brute force
    """
    scope = 'authentication'
    rate = '5/minute'  # 5 tentativas por minuto

class LoginThrottle(AnonRateThrottle):
    """Rate limit para login - 5 tentativas por minuto"""
    scope = 'login'
    rate = '5/minute'

class RegistrationThrottle(AnonRateThrottle):
    """Rate limit para registro - 3 por hora"""
    scope = 'registration'
    rate = '3/hour'

class ActivationThrottle(AnonRateThrottle):
    """Rate limit para ativação - 10 por hora"""
    scope = 'activation'
    rate = '10/hour'

class PasswordResetThrottle(AnonRateThrottle):
    """Rate limit para reset de senha - 3 por hora"""
    scope = 'password_reset'
    rate = '3/hour'

class UserDeleteThrottle(UserRateThrottle):
    """Rate limit para deleção de usuário - 5 por dia"""
    scope = 'user_delete'
    rate = '5/day'

class GeneralUserThrottle(UserRateThrottle):
    """Rate limit geral para usuários autenticados"""
    scope = 'general_user'
    rate = '1000/hour'

class GeneralAnonThrottle(AnonRateThrottle):
    """Rate limit geral para usuários anônimos"""
    scope = 'general_anon'
    rate = '100/hour'
