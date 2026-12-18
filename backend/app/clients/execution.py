"""Keep cancelled OPC UA requests distinct from asyncio task cancellation."""

import asyncio
import logging
from concurrent.futures import CancelledError, TimeoutError as RequestTimeout

from opcua import ua

logger = logging.getLogger(__name__)
STALE_NODE_ERRORS = (ua.uaerrors.BadNodeIdUnknown, ua.uaerrors.BadNodeIdInvalid)

logger = logging.getLogger(__name__)


class OpcUaConnectionError(ConnectionError):
    pass


def _invoke(function, args):
    try:
        return function(*args)
    except (CancelledError, RequestTimeout, OSError,
            ua.uaerrors.BadSessionClosed, ua.uaerrors.BadSessionIdInvalid,
            ua.uaerrors.BadSecureChannelClosed, ua.uaerrors.BadConnectionClosed) as error:
        # Convert here, before asyncio converts concurrent CancelledError into
        # asyncio.CancelledError and incorrectly terminates the worker task.
        raise OpcUaConnectionError(f"OPC UA request interrupted: {type(error).__name__}: {error}") from error


async def run_opc_ordered(executor, operation):
    """Führt eine OPC-UA-Operation auf einem eigenen Executor aus und lässt sie bei Taskcancel geordnet auslaufen.

    Ein abgebrochener Request kommt als `OpcUaConnectionError` an, ein Cancel des aufrufenden Tasks bleibt ein Cancel.
    """
    # Bugfix #100: Über `_invoke` wird ein von python-opcua abgebrochener Request schon im I/O-Thread
    # zum Verbindungsfehler. Sonst macht asyncio daraus `asyncio.CancelledError` und beendet den Worker.
    future = asyncio.get_running_loop().run_in_executor(executor, _invoke, operation, ())
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # Bugfix #100: Scheitert die laufende Operation während eines echten Taskcancels, darf ihr Fehler
        # das Cancel nicht ersetzen. Sonst finge die Workerschleife ihn ab und liefe trotz stop() weiter.
        await asyncio.wait({future})
        if not future.cancelled() and future.exception() is not None:
            logger.warning("Die PLC-Operation scheiterte während des Abbruchs: %s", future.exception())
        raise


async def run_opc(function, *args):
    return await asyncio.get_running_loop().run_in_executor(None, _invoke, function, args)


def refresh_stale_nodes(operation, disconnect, retry_read):
    """Löst nach ungültigen NodeIds nur rein lesende Vorgänge erneut auf."""
    for attempt in range(2 if retry_read else 1):
        try:
            return _invoke(operation, ())
        except STALE_NODE_ERRORS:
            try:
                disconnect()
            except Exception:
                logger.warning("Die ungültige OPC-UA-Verbindung konnte nicht getrennt werden.", exc_info=True)
            if not retry_read or attempt == 1:
                raise
