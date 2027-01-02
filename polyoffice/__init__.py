"""PolyOffice v1.0 multi-provider AI office."""
import os as _po_os

__version__ = '2.49.0'

if _po_os.name == "nt":
    try:
        from .providers.process_guard import install_windows_silent_popen_guard as _install_silent_guard
        _install_silent_guard()
    except Exception as _po_init_exc:
        import logging as _po_init_log
        _po_init_log.getLogger(__name__).debug("silent popen guard init skipped: %s", _po_init_exc)
