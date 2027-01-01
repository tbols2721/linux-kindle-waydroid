"""Check the existing Waydroid session manager without activating services.

Only the presence or absence of an authorized session is reported. No session
fields are logged; all failures are unknown and block a new reader session.
"""
import sys

SERVICE = "id.waydro.Container"
PATH = "/ContainerManager"
INTERFACE = "id.waydro.ContainerManager"


def session_state(bus):
    """Read the upstream a{ss} GetSession contract from its existing owner."""
    owner = bus.get_name_owner(SERVICE)
    if not isinstance(owner, str) or not owner.startswith(":"):
        raise ValueError("unknown unique owner")
    if bus.get_unix_user(owner) != 0:
        raise ValueError("unexpected container service owner")
    # A unique destination cannot activate a service by well-known name.
    # Avoid automatic introspection and never call a mutating method.
    session = bus.call_blocking(
        owner, PATH, INTERFACE, "GetSession", "", (), timeout=2.0
    )
    if bus.get_name_owner(SERVICE) != owner:
        raise ValueError("container service owner changed")
    if not isinstance(session, dict):
        raise ValueError("invalid session reply")
    # dbus-python exposes the dictionary signature. A missing or differing
    # signature is not the declared upstream a{ss} reply.
    if str(getattr(session, "signature", "")) != "ss":
        raise ValueError("invalid session reply signature")
    if any(not isinstance(k, str) or not isinstance(v, str)
           for k, v in session.items()):
        raise ValueError("invalid session reply fields")
    # A nonempty reply always means an existing session, irrespective of
    # its reported LXC state or any fields that might be missing.
    return "PRESENT" if session else "EMPTY"


def main():
    try:
        import dbus
        state = session_state(dbus.SystemBus())
    except Exception:
        # Do not disclose service exceptions or identifying session fields.
        print("Could not establish Waydroid session status.", file=sys.stderr)
        return 1
    print(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
