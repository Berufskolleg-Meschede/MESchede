"""Serialisiertes PLC-I/O, konsistente Snapshots und identitätsgeprüfter Reset."""

import asyncio
import threading
from concurrent.futures import CancelledError as RequestCancelled
from unittest.mock import MagicMock

import pytest
from opcua import ua

from app.clients.plc_order_gateway import PlcOrderGateway
from app.domain.order_run import OrderType
from app.models.settings import Settings
from tests.test_opc_ua_client import _make_client, _make_mock_node, _make_order_tree


@pytest.fixture
def gateway_tree():
    """Verwendet ausschließlich simulierte OPC-UA-Knoten."""
    gateway = PlcOrderGateway('unused-test-url')
    client = _make_client()
    root, header, content, products = _make_order_tree(True)
    header[0].get_value.return_value = 1
    content[1].get_value.return_value = 2
    feedback = _make_mock_node("Feedback")
    feedback.get_children.return_value = [_make_mock_node("StatusMES", value=5)]
    root.get_children.return_value.append(feedback)
    header[-1].get_value.return_value = 1
    gateway.client = client
    gateway.roots = {kind:root for kind in OrderType}
    gateway.root_names = ('MESAuftragProduktion', 'MESAuftragKommissionieren', 'DB_MES_Schnittstelle')
    try:
        yield gateway,client,root,header,content,products
    finally:
        asyncio.run(gateway.close())


def test_changed_feedback_during_snapshot_is_rejected(gateway_tree):
    gateway, _, root, *_ = gateway_tree
    status, = root.get_children.return_value[-1].get_children.return_value
    status.get_value.side_effect = [1, 5]
    with pytest.raises(ValueError,match='änderte sich'):
        asyncio.run(gateway.read(OrderType.PRODUCTION))


def test_stale_node_is_resolved_again_for_reads_but_writes_are_not_repeated():
    gateway = PlcOrderGateway("unused-test-url")
    gateway._disconnect = MagicMock()
    read = MagicMock(side_effect=[ua.uaerrors.BadNodeIdUnknown(), "fresh"])
    write = MagicMock(side_effect=ua.uaerrors.BadNodeIdInvalid)
    try:
        assert asyncio.run(gateway._invoke(read, retry_read=True)) == "fresh"
        assert read.call_count == 2
        with pytest.raises(ua.uaerrors.BadNodeIdInvalid):
            asyncio.run(gateway._invoke(write))
        write.assert_called_once()
        assert gateway._disconnect.call_count == 2
    finally:
        asyncio.run(gateway.close())


def test_reset_clears_inputs_then_count_then_command(gateway_tree):
    gateway,client,root,header,content,products = gateway_tree
    events = []
    for product in products:
        for node in product.get_children():
            node.get_value.return_value = 'old' if node.get_browse_name().Name == 'Produkttext' else 7
    nodes = [node for product in products for node in product.get_children()] + [content[1],header[-1]]
    for node in nodes:
        def record(dv,n=node):
            """Erlaubt echtes Readback nach jedem simulierten Schreibzugriff."""
            events.append((n.get_browse_name().Name,dv.Value.Value))
            n.get_value.return_value = dv.Value.Value
        node.set_data_value.side_effect = record
    asyncio.run(gateway.acknowledge(OrderType.PRODUCTION,1))
    assert events[-2:] == [('Anzahl',0),('Auftragssteuerung_MES',0)]
    assert len(events) == 12
    header[-2].set_data_value.assert_not_called()


def test_foreign_order_is_not_reset_even_with_end_signal(gateway_tree):
    gateway,client,root,header,content,products = gateway_tree
    with pytest.raises(ValueError,match='Auftragsidentität'):
        asyncio.run(gateway.acknowledge(OrderType.PRODUCTION,99))
    for product in products:
        for node in product.get_children():
            node.set_data_value.assert_not_called()
    header[-1].set_data_value.assert_not_called()


def test_failed_count_readback_never_sends_reset_command(gateway_tree):
    gateway,client,root,header,content,products = gateway_tree
    content[1].set_data_value.side_effect = None
    with pytest.raises(ValueError,match='Produktanzahl'):
        asyncio.run(gateway.acknowledge(OrderType.PRODUCTION,1))
    header[-1].set_data_value.assert_not_called()


def test_configured_root_names_are_refreshed_without_reconnecting():
    configured = Settings(opcua_node_production_order="ProductionAtStartup")
    gateway = PlcOrderGateway('unused-test-url', settings_provider=lambda: configured)
    client = _make_client()
    database = object()
    gateway.client = client
    gateway.connected = True
    client._find_node_by_name_sync = MagicMock(return_value=database)
    client._get_child = MagicMock(side_effect=lambda parent, name: (parent, name))

    assert gateway._root(OrderType.PRODUCTION) == (database, "ProductionAtStartup")
    configured.opcua_node_production_order = "ProductionAfterSettingsChange"
    assert gateway._root(OrderType.PRODUCTION) == (database, "ProductionAfterSettingsChange")
    assert client.client.connect.call_count == 0
    assert client._find_node_by_name_sync.call_count == 2
    asyncio.run(gateway.close())


def test_cancel_waits_for_inflight_io_before_closing_gateway():
    entered,release,completed = threading.Event(),threading.Event(),threading.Event()
    gateway = PlcOrderGateway('unused-test-url')
    def operation():
        """Blockiert gezielt eine synchrone Operation, ohne echten Netzwerkzugriff."""
        entered.set()
        assert release.wait(5)
        completed.set()
    async def scenario():
        """Prüft, dass Cancel kein noch laufendes PLC-Schreiben freigibt."""
        task = asyncio.create_task(gateway._invoke(operation))
        try:
            assert await asyncio.to_thread(entered.wait,2)
            task.cancel()
            await asyncio.sleep(0.01)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert completed.is_set()
        finally:
            release.set()
            await gateway.close()
    asyncio.run(scenario())


def _interrupted_request():
    """Simuliert python-opcua, das eine offene Anfrage beim Verbindungsabbruch abbricht."""
    raise RequestCancelled()


def test_request_cancelled_by_connection_loss_is_reported_as_connection_error():
    """Issue #100: ein abgebrochener OPC-UA-Request ist ein Verbindungsfehler, kein Taskcancel."""
    gateway = PlcOrderGateway('unused-test-url')
    async def scenario():
        """Ruft die Executor-Grenze ohne echten Netzwerkzugriff auf."""
        try:
            with pytest.raises(ConnectionError):
                await gateway._invoke(_interrupted_request)
        finally:
            await gateway.close()
    asyncio.run(scenario())


def test_read_interrupted_mid_request_raises_connection_error(gateway_tree):
    """Issue #100: auch ein laufender Snapshot meldet den Abbruch als behandelbaren `OSError`."""
    gateway,client,*_ = gateway_tree
    client.client.uaclient.read.side_effect = RequestCancelled()
    with pytest.raises(OSError):
        asyncio.run(gateway.read(OrderType.PRODUCTION))


def test_task_cancel_stays_cancel_when_inflight_request_is_interrupted():
    """Issue #100: scheitert die laufende Operation beim Stoppen, bleibt das Taskcancel erhalten."""
    entered,release = threading.Event(),threading.Event()
    gateway = PlcOrderGateway('unused-test-url')
    def operation():
        """Blockiert, bis der Task abgebrochen ist, und verliert dann die Verbindung."""
        entered.set()
        assert release.wait(5)
        raise RequestCancelled()
    async def scenario():
        """Ein Fehler der Operation darf das Cancel nicht durch einen abfangbaren Fehler ersetzen."""
        task = asyncio.create_task(gateway._invoke(operation))
        try:
            assert await asyncio.to_thread(entered.wait,2)
            task.cancel()
            await asyncio.sleep(0.01)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()
            await gateway.close()
    asyncio.run(scenario())
