def user_roles(request):
    if not request.user.is_authenticated:
        return {
            'is_administrator': False,
            'is_supervisor': False,
            'is_engineer': False,
            'user_role_name': 'Anonymous',
        }

    is_admin = request.user.is_superuser or request.user.groups.filter(name='Administrator').exists()
    is_sup = request.user.groups.filter(name='Supervisor').exists()
    is_eng = request.user.groups.filter(name='Engineer').exists()

    role_name = 'Engineer'
    if is_admin:
        role_name = 'Administrator'
    elif is_sup:
        role_name = 'Supervisor'

    return {
        'is_administrator': is_admin,
        'is_supervisor': is_sup,
        'is_engineer': is_eng,
        'user_role_name': role_name,
    }

