"""Geordnete PLC-Zugriffe über die vorhandene OPC-UA-Implementierung."""

import asyncio
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from itertools import batched
from typing import Protocol

from app.clients.execution import refresh_stale_nodes
from app.clients.opc_ua_client import OpcUaClient
from app.domain.order_run import OrderType
from app.domain.plc_snapshot import PlcSnapshot, ProductObservation
from app.models.mes_auftrag import MESAuftrag
from app.models.order_input import CatalogProduct, OrderCatalog, CATALOG_BYTE_FIELDS, CATALOG_REAL_FIELDS


logger = logging.getLogger(__name__)


class PlcGateway(Protocol):
    """Definiert die tatsächliche Austauschgrenze für Liveclient und Tests."""

    async def read(self, kind: OrderType) -> PlcSnapshot:
        """Liest einen zugeordneten Auftragsslot."""
        ...

    async def read_input_catalog(self, kind: OrderType) -> OrderCatalog:
        """Liest Produktspezifikationen und vorhandene Queue-Slots ohne Steuerungsaktion."""
        ...

    async def write(self, kind: OrderType, payload: MESAuftrag) -> None:
        """Schreibt vorbereitete Eingabedaten und zuletzt den Startbefehl."""
        ...

    async def acknowledge(self, kind: OrderType, expected_order_number: int) -> None:
        """Quittiert einen bereits dauerhaft gesicherten Abschluss."""
        ...

    async def close(self) -> None:
        """Beendet die Verbindung erst nach bereits begonnenen Operationen."""
        ...


class PlcOrderGateway:
    """Serialisiert synchrone Clientoperationen in genau einem I/O-Thread."""

    def __init__(self, url: str, settings_provider=None) -> None:
        """Legt Verbindungen erst bei einer tatsächlichen Operation an."""
        self.url = url
        if settings_provider is None:
            from app.services.settings_service import get_current_settings

            settings_provider = get_current_settings
        self.settings_provider = settings_provider
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mes-plc")
        self.client: OpcUaClient | None = None
        self.connected = False
        self.roots: dict[OrderType, object] = {}
        self.root_names: tuple[str, str, str] | None = None
        self.database = None
        self.structure_settings = None

    async def _invoke(self, operation, *, retry_read=False):
        """Lässt eine begonnene I/O-Operation auch bei Taskcancel geordnet auslaufen."""
        future = asyncio.get_running_loop().run_in_executor(
            self.executor, refresh_stale_nodes, operation, self._disconnect, retry_read,
        )
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            await future
            raise

    def _root(self, kind: OrderType):
        """Löst konfigurierte Auftragsslots auf dem I/O-Thread auf."""
        configured = self.settings_provider()
        root_names = (
            configured.opcua_node_production_order,
            configured.opcua_node_delivery_order,
            "DB_MES_Schnittstelle",
        )
        if self.client is None:
            if not self.url:
                raise ValueError("Die OPC-UA-Adresse ist nicht konfiguriert.")
            self.client = OpcUaClient(self.url)
        structure_settings = (
            configured.opcua_node_kopf, configured.opcua_node_auftragssteuerung,
            configured.opcua_node_feedback, configured.opcua_node_status,
            configured.opcua_node_inhalt, configured.opcua_node_produktqueue_pattern,
        )
        if (root_names, structure_settings) != (self.root_names, self.structure_settings):
            self.client.invalidate_structure()
            self.structure_settings = structure_settings
        if not self.roots or root_names != self.root_names:
            try:
                if not self.connected:
                    self.client.connect_sync()
                    self.connected = True
                database = self.client._find_node_by_name_sync(
                    self.client.client.get_objects_node(), root_names[2], None,
                )
                if database is None:
                    raise KeyError(f"{root_names[2]} ist im OPC-UA-Server nicht vorhanden.")
                self.roots = {
                    OrderType.PRODUCTION: self.client._get_child(database, root_names[0]),
                    OrderType.DELIVERY: self.client._get_child(database, root_names[1]),
                }
                self.database = database
                self.root_names = root_names
            except Exception:
                try:
                    self._disconnect()
                except Exception:
                    logger.warning("Die fehlgeschlagene OPC-UA-Verbindung konnte nicht getrennt werden.", exc_info=True)
                raise
        return self.roots[kind]

    def _order_state_nodes(self, root, configured):
        header = self.client._get_child(root, configured.opcua_node_kopf)
        content = self.client._get_child(root, configured.opcua_node_inhalt)
        feedback = self.client._get_child(root, configured.opcua_node_feedback)
        nodes = [
            self.client._get_child(header, "Auftragsnummer"),
            self.client._get_child(content, "Anzahl"),
            self.client._get_child(feedback, configured.opcua_node_status),
            self.client._get_child(header, configured.opcua_node_auftragssteuerung),
        ]
        return content, nodes

    def _read_products(self, content, count, pattern):
        fields = ("ProduktID", "Seriennummer", "Sequenznummer", "Status", "Fehlercode")
        positions = {}
        nodes = []
        for index in range(count):
            slot = self.client._get_product_queue_item(content, index, pattern)
            children = self.client.children_by_name(slot)
            for name in fields:
                if name in children:
                    positions[index, name] = len(nodes)
                    nodes.append(children[name])
        values = self.client.read_values(nodes, optional=True)
        products = []
        for index in range(count):
            observed = []
            for name in fields:
                position = positions.get((index, name))
                value = None if position is None else values[position]
                observed.append(value if type(value) is int else None)
            products.append(ProductObservation(index, *observed))
        return tuple(products)

    def _read_sync(self, kind: OrderType) -> PlcSnapshot:
        """Verwirft Produktdaten, wenn sich der Auftragszustand während des Lesens ändert."""
        root = self._root(kind)
        configured = self.settings_provider()
        content, controls = self._order_state_nodes(root, configured)
        initial = self.client.read_values(controls)
        _, count, _, _ = initial
        if type(count) is not int or not 0 <= count <= 255:
            raise ValueError("Die PLC liefert eine ungültige Produktanzahl.")
        products = self._read_products(content, count, configured.opcua_node_produktqueue_pattern)
        final = self.client.read_values(controls)
        if any(type(value) is not int for value in (*initial, *final)):
            raise ValueError("Die PLC liefert ungültige Auftrags- oder Statuswerte.")
        if final != initial:
            raise ValueError("Der PLC-Auftragszustand änderte sich während der Beobachtung.")
        number, count, status, command = final
        return PlcSnapshot(kind, number, command, status, datetime.now(timezone.utc), products, count)

    async def read(self, kind: OrderType) -> PlcSnapshot:
        """Liest den Slot ohne Schreibzugriff auf MES-, HMI- oder Feedbackwerte."""
        return await self._invoke(lambda: self._read_sync(kind), retry_read=True)

    def _read_input_catalog_sync(self, kind: OrderType) -> OrderCatalog:
        """Verlangt tatsächliche ID-/Textfelder und lückenlose Queue-Slots ab null."""
        root = self._root(kind)
        catalog = self.client._get_child(self.database, "Produktspezifikation")
        records = []
        identity_nodes = []
        for name, node in self.client.children_by_name(catalog).items():
            index = name.rsplit("[", 1)[-1].rstrip("]")
            if not index.isdecimal() or int(index) == 0:
                continue
            fields = self.client.children_by_name(node)
            records.append((int(index), fields))
            identity_nodes.extend((fields["ProduktID"], fields["Produkttext"]))
        identities = batched(self.client.read_values(identity_nodes), 2, strict=True)
        specification_fields = (*CATALOG_BYTE_FIELDS, *CATALOG_REAL_FIELDS)
        specification_nodes = []
        occupied = []
        for (index, fields), (product_id, text) in zip(records, identities, strict=True):
            if product_id == 0 and text == "":
                continue
            occupied.append((index, product_id, text))
            specification_nodes.extend(fields[field] for field in specification_fields)
        values = iter(self.client.read_values(specification_nodes))
        products = []
        for index, product_id, text in occupied:
            specification = {}
            for field in CATALOG_BYTE_FIELDS:
                value = next(values)
                if type(value) is not int or not 0 <= value <= 255:
                    raise ValueError(f"Das SPS-Bauplanfeld {field} ist kein gültiger USInt-Wert.")
                specification[field] = value
            for field in CATALOG_REAL_FIELDS:
                value = next(values)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"Das SPS-Bauplanfeld {field} ist kein endlicher Zahlenwert.")
                specification[field] = value
            products.append(CatalogProduct(product_id=product_id, product_text=text,
                                           source_index=index, specification=specification))
        if len({item.product_id for item in products}) != len(products):
            raise ValueError("Die Produktspezifikationen enthalten doppelte Produkt-IDs.")
        configured = self.settings_provider()
        content = self.client._get_child(root, configured.opcua_node_inhalt)
        pattern = configured.opcua_node_produktqueue_pattern
        names = self.client.queue_children(content, pattern)
        capacity = 0
        while capacity < 255 and (str(capacity) in names or pattern.format(index=capacity) in names):
            capacity += 1
        return OrderCatalog(products=products, capacity=capacity, observed_at=datetime.now(timezone.utc))

    async def read_input_catalog(self, kind: OrderType) -> OrderCatalog:
        """Serialisiert die reine Katalog-/Kapazitätsabfrage mit dem vorhandenen PLC-I/O."""
        return await self._invoke(lambda: self._read_input_catalog_sync(kind), retry_read=True)

    async def write(self, kind: OrderType, payload: MESAuftrag) -> None:
        """Nutzt den vorhandenen validierten Writer mit Start als letzter Operation."""
        def operation():
            """Schreibt den ausgewählten Auftrag ausschließlich im I/O-Thread."""
            root = self._root(kind)
            configured = self.settings_provider()
            self.client.write_order(
                root, payload, 1 if kind == OrderType.PRODUCTION else 4,
                configured.opcua_node_kopf, configured.opcua_node_inhalt,
                configured.opcua_node_auftragssteuerung, configured.opcua_node_produktqueue_pattern,
            )
        await self._invoke(operation)

    async def acknowledge(self, kind: OrderType, expected_order_number: int) -> None:
        """Löscht MES-Eingaben und Anzahl vor dem abschließenden Resetkommando."""
        def operation():
            """Quittiert den passenden Slot ohne Änderung an HMI oder Feedback."""
            root = self._root(kind)
            configured = self.settings_provider()
            _, controls = self._order_state_nodes(root, configured)
            number, status, command = self.client.read_values([controls[0], *controls[2:]])
            if number != expected_order_number:
                raise ValueError("Die PLC-Auftragsidentität änderte sich vor dem Reset.")
            if status != 5 or command != 1:
                raise ValueError("Der PLC-Abschluss ist vor dem Reset nicht mehr bestätigt.")
            self.client.clear_product_queue(root, configured.opcua_node_inhalt, configured.opcua_node_produktqueue_pattern)
            self.client.write_anzahl(root, 0, configured.opcua_node_inhalt)
            if self.client.read_anzahl(root, configured.opcua_node_inhalt) != 0:
                raise ValueError("Die PLC-Produktanzahl wurde beim Reset nicht auf null bestätigt.")
            self.client.write_auftragssteuerung(root, 0, configured.opcua_node_kopf, configured.opcua_node_auftragssteuerung)
        await self._invoke(operation)

    def _disconnect(self) -> None:
        """Beendet die Clientverbindung auf demselben I/O-Thread."""
        client, self.client = self.client, None
        self.connected = False
        self.roots = {}
        self.root_names = None
        self.database = None
        self.structure_settings = None
        if client is not None:
            client.disconnect_sync()

    async def reconnect(self) -> None:
        """Verwirft eine fehlgeschlagene Verbindung vor dem nächsten Leseversuch."""
        await self._invoke(self._disconnect)

    async def close(self) -> None:
        """Entleert den I/O-Ausführungsweg vor dem Beenden des Executors."""
        try:
            await self._invoke(self._disconnect)
        finally:
            self.executor.shutdown(wait=True, cancel_futures=False)
