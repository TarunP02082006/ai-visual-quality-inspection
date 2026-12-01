from functools import wraps
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from rest_framework import permissions

def is_supervisor(user):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name='Supervisor').exists())

def is_engineer(user):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name='Engineer').exists())

def is_administrator(user):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name='Administrator').exists())


class IsSupervisorPermission(permissions.BasePermission):
    """
    Allows access only to Supervisors (or superusers).
    """
    def has_permission(self, request, view):
        return is_supervisor(request.user)


class IsEngineerPermission(permissions.BasePermission):
    """
    Allows access to Engineers (or superusers).
    """
    def has_permission(self, request, view):
        return is_engineer(request.user)


class UploadPermission(permissions.BasePermission):
    """
    DRF permission class for upload endpoints.
    Denies access (403 Forbidden) if called by a Supervisor.
    Allows authenticated Engineers.
    """
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        if request.user.groups.filter(name='Supervisor').exists():
            return False
        return is_engineer(request.user)


def supervisor_required(view_func):
    """
    Decorator for views that checks if the user is a Supervisor.
    If an Engineer or non-supervisor accesses it, returns HTTP 403 Forbidden.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if not is_supervisor(request.user):
            return HttpResponseForbidden("Access Denied: Only Supervisors are authorized to perform reviews.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def upload_access_required(view_func):
    """
    Decorator for views where image uploads occur (/inspect/single/ and /inspect/batch/).
    Returns HTTP 403 Forbidden if accessed by a Supervisor.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if request.user.groups.filter(name='Supervisor').exists():
            return HttpResponseForbidden("Access Denied: Supervisors are not permitted to access upload features.")
        if not is_engineer(request.user):
            return HttpResponseForbidden("Access Denied: You do not have permission to view this page.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def inspection_participant_required(view_func):
    """
    Decorator for views accessible by Engineers, Supervisors, and Administrators.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if not (is_engineer(request.user) or is_supervisor(request.user) or is_administrator(request.user)):
            return HttpResponseForbidden("Access Denied: You do not have permission to view this page.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view

