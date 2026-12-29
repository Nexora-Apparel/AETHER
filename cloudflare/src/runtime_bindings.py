"""Robust access to Cloudflare Worker environment bindings."""


def read_runtime_binding(runtime_env, name):
    """Read a binding by exact mapping key, then attribute, then normalized name.

    Exact names are always preferred. The normalized fallback supports runtimes
    that expose non-identifier binding names as underscore attributes.
    """
    try:
        value = runtime_env[name]
    except (KeyError, TypeError, AttributeError):
        value = None
    if value is not None:
        return value

    try:
        value = getattr(runtime_env, name, None)
    except Exception:
        value = None
    if value is not None:
        return value

    normalized = name.upper().replace("-", "_")
    if normalized != name:
        try:
            return getattr(runtime_env, normalized, None)
        except Exception:
            return None
    return None
