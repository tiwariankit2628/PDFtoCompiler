from .models import AuditLog


def log_audit(user, action, description, request=None):
    """
    Utility function to record audit log events.
    """
    # The same rule as the throttle: X-Forwarded-For is attacker-controlled
    # unless the deployment says a trusted proxy overwrites it, so an audit row
    # must not record a spoofed address as fact.
    from apps.core.throttle import client_ip
    ip = client_ip(request) if request else None

    return AuditLog.objects.create(
        user=user if user and user.is_authenticated else None,
        action=action,
        description=description,
        ip_address=ip,
    )

