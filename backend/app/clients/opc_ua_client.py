import logging
from collections import deque
from datetime import date, time as dt_time, datetime
from typing import Any

from opcua import Client, ua
from opcua.ua.ua_binary import variant_to_binary
from .base import ProductionClient
from .execution import run_opc
from ..models.mes_auftrag import MESAuftrag

logger = logging.getLogger(__name__)

_STALE_NODE_CODES = {ua.StatusCodes.BadNodeIdUnknown, ua.StatusCodes.BadNodeIdInvalid}


class OpcUaClient(ProductionClient):
    _FIELD_NAME_MAP = {"Prioritaet": "Priorität"}
    _CHILD_NAME_ALIASES = {
        "Produktspezifikation": ("Produktspezifikationen",),
        # Prefer the correctly spelled commissioning node; accept the former PLC spelling for compatibility.
        "MESAuftragKommissionieren": ("MESAuftragKommisionieren",),
        # Some PLC exports spell the feedback status field with an underscore.
        "StatusMES": ("Status_MES",),
    }

    def __init__(self, url: str, *, max_nodes_per_read: int = 100, max_nodes_per_write: int = 100) -> None:
        if min(max_nodes_per_read, max_nodes_per_write) < 1:
            raise ValueError("OPC-UA-Blockgrößen müssen positiv sein.")
        self.client = Client(url)
        self._local_limits = {"read": max_nodes_per_read, "write": max_nodes_per_write}
        self._limits: dict[str, int] = {}
        self._children: dict[ua.NodeId, dict[str, Any]] = {}
        self._variant_types: dict[ua.NodeId, ua.VariantType] = {}

    def invalidate_structure(self) -> None:
        """Verwirft NodeIds und Typinformationen der bisherigen Struktur."""
        self._children.clear()
        self._variant_types.clear()

    def connect_sync(self) -> None:
        self.invalidate_structure()
        self._limits.clear()
        self.client.connect()

    def disconnect_sync(self) -> None:
        self.invalidate_structure()
        self._limits.clear()
        self.client.disconnect()

    async def connect(self):
        try:
            await run_opc(self.connect_sync)
            print("Connected to OPC UA server")
        except Exception as e:
            print(f"Error connecting to OPC UA server: {e}")
            return False

    async def disconnect(self):
        try:
            await run_opc(self.disconnect_sync)
            print("Disconnected from OPC UA server")
        except Exception as e:
            print(f"Error disconnecting from OPC UA server: {e}")
            return False

    async def browse_nodes(self, node=None):
        if node is None:
            node = self.client.get_root_node()
        print(f"Node: {node.get_display_name().Text} | NodeId: {node.nodeid}")
        try:
            children = node.get_children()
            for child in children:
                print(child.get_display_name().Text)
                await self.browse_nodes(child)
        except Exception:
            pass  # Node might not have children

    async def find_node_by_name(
        self,
        name: str,
        namespace_index: int | None = None,
        node=None,
    ):
        root = node if node is not None else self.client.get_objects_node()
        logger.info("Looking for OPC UA node %s", name)
        return await run_opc(self._find_node_by_name_sync, root, name, namespace_index)

    def _find_node_by_name_sync(self, node, name: str, namespace_index: int | None):
        browse_name = node.get_browse_name()
        if (
            (namespace_index is None or browse_name.NamespaceIndex == namespace_index)
            and (browse_name.Name == name or (
                namespace_index is None and node.get_display_name().Text == name
            ))
        ):
            return node

        # The OPC UA address space is a graph. Breadth-first browsing avoids
        # descending through a large unrelated branch before reaching PLC DBs;
        # visited IDs prevent cycles and duplicate traversal of shared nodes.
        pending = deque([node])
        visited = {node.nodeid.to_string()}
        while pending:
            current = pending.popleft()
            # Browse responses already contain names, avoiding two additional
            # Read requests for every node merely to discover its name.
            for reference in current.get_children_descriptions():
                browse_name = reference.BrowseName
                if (
                    (namespace_index is None or browse_name.NamespaceIndex == namespace_index)
                    and (browse_name.Name == name or (
                        namespace_index is None and reference.DisplayName.Text == name
                    ))
                ):
                    found = self.client.get_node(reference.NodeId)
                    logger.info("Found OPC UA node %s: %s", name, reference.NodeId)
                    return found
                node_id = reference.NodeId.to_string()
                if node_id not in visited:
                    visited.add(node_id)
                    pending.append(self.client.get_node(reference.NodeId))

        logger.warning("OPC UA node %s not found after browsing %s nodes", name, len(visited))
        return None

    async def find_db_mes_schnittstelle(self, namespace_index: int | None = None):
        return await self.find_node_by_name("DB_MES_Schnittstelle", namespace_index)

    def children_by_name(self, node) -> dict[str, Any]:
        """Nutzt BrowseName und NodeId direkt aus demselben Browse-Ergebnis."""
        if node.nodeid not in self._children:
            children = {}
            for reference in self._browse_children(node.nodeid):
                name = reference.BrowseName.Name
                if name not in children:
                    children[name] = self.client.get_node(reference.NodeId)
            self._children[node.nodeid] = children
        return self._children[node.nodeid]

    def _browse_children(self, node_id):
        description = ua.BrowseDescription()
        description.NodeId = node_id
        description.BrowseDirection = ua.BrowseDirection.Forward
        description.ReferenceTypeId = ua.NodeId(ua.ObjectIds.HierarchicalReferences)
        description.IncludeSubtypes = True
        description.ResultMask = ua.BrowseResultMask.BrowseName
        params = ua.BrowseParameters()
        params.NodesToBrowse = [description]
        results = self.client.uaclient.browse(params)
        while True:
            self._check_result_count(results, 1)
            result = results[0]
            self._check_status(result.StatusCode, node_id)
            yield from result.References
            if not result.ContinuationPoint:
                return
            next_page = ua.BrowseNextParameters()
            next_page.ContinuationPoints = [result.ContinuationPoint]
            results = self.client.uaclient.browse_next(next_page)

    def _get_child(self, node, browse_name: str):
        children = self.children_by_name(node)
        candidates = (browse_name, *self._CHILD_NAME_ALIASES.get(browse_name, ()))
        for candidate in candidates:
            if candidate in children:
                if candidate != browse_name:
                    logger.info("OPC UA child %s resolved using PLC spelling %s", browse_name, candidate)
                return children[candidate]
        available = ", ".join(map(repr, children)) or "(none)"
        raise KeyError(
            f"OPC UA child node not found: {browse_name!r} under {node.nodeid}. "
            f"Available children: {available}"
        )

    def _read_request(self, node_ids):
        params = ua.ReadParameters()
        params.TimestampsToReturn = ua.TimestampsToReturn.Neither
        for node_id in node_ids:
            item = ua.ReadValueId()
            item.NodeId = node_id
            item.AttributeId = ua.AttributeIds.Value
            params.NodesToRead.append(item)
        return self.client.uaclient.read(params)

    def _write_request(self, writes):
        params = ua.WriteParameters()
        for node, value in writes:
            item = ua.WriteValue()
            item.NodeId = node.nodeid
            item.AttributeId = ua.AttributeIds.Value
            item.Value = value
            params.NodesToWrite.append(item)
        return self.client.uaclient.write(params)

    @staticmethod
    def _check_result_count(results, expected):
        if len(results) != expected:
            raise ValueError(f"OPC UA returned {len(results)} results for {expected} nodes")

    def _load_limits(self) -> None:
        limit_ids = [
            ua.NodeId(ua.ObjectIds.Server_ServerCapabilities_OperationLimits_MaxNodesPerRead),
            ua.NodeId(ua.ObjectIds.Server_ServerCapabilities_OperationLimits_MaxNodesPerWrite),
        ]
        results = []
        if self._local_limits["read"] > 1:
            try:
                results = self._read_request(limit_ids)
            except ua.uaerrors.BadTooManyOperations:
                pass
            else:
                self._check_result_count(results, len(limit_ids))
        if not results:
            for node_id in limit_ids:
                response = self._read_request([node_id])
                self._check_result_count(response, 1)
                results.extend(response)
        for service, result in zip(("read", "write"), results, strict=True):
            maximum = result.Value.Value if result.StatusCode.is_good() and result.Value is not None else None
            local_limit = self._local_limits[service]
            self._limits[service] = min(local_limit, maximum) if type(maximum) is int and maximum > 0 else local_limit

    def _request_batches(self, service, items, request, validate):
        if not items:
            return []
        if not self._limits:
            self._load_limits()
        offset = 0
        results = []
        while offset < len(items):
            chunk = items[offset:offset + self._limits[service]]
            try:
                response = request(chunk)
            except ua.uaerrors.BadTooManyOperations:
                if len(chunk) == 1:
                    raise
                self._limits[service] = len(chunk) // 2
                continue
            self._check_result_count(response, len(chunk))
            results.extend(validate(item, result) for item, result in zip(chunk, response, strict=True))
            offset += len(chunk)
        return results

    @staticmethod
    def _check_status(status, node_id) -> None:
        try:
            status.check()
        except ua.UaStatusCodeError as error:
            error.add_note(f"OPC UA NodeId: {node_id}")
            raise

    def _read_data_values(self, nodes, *, optional=False):
        def validate(node_id, result):
            if optional and result.StatusCode.value not in _STALE_NODE_CODES and (
                result.Value is None or not result.StatusCode.is_good()
            ):
                return None
            self._check_status(result.StatusCode, node_id)
            if result.Value is None:
                raise ValueError(f"OPC UA returned no value for {node_id}")
            return result.Value

        node_ids = [node.nodeid for node in nodes]
        return self._request_batches("read", node_ids, self._read_request, validate)

    def read_values(self, nodes, *, optional=False) -> list[Any]:
        """Liest die angefragten Nodes in derselben Reihenfolge."""
        return [variant.Value if variant is not None else None
                for variant in self._read_data_values(nodes, optional=optional)]

    def _write_values(self, writes) -> None:
        def validate(write, status):
            node_id = write[0].nodeid
            self._check_status(status, node_id)
            if status.value != ua.StatusCodes.Good:
                raise ValueError(f"OPC UA write not confirmed as requested for {node_id}: {status.name}")

        try:
            self._request_batches("write", writes, self._write_request, validate)
        except ua.uaerrors.BadTypeMismatch:
            self._variant_types.clear()
            raise

    def read_auftragssteuerung(
        self, root_node, kopf_node: str = "Kopf", auftragssteuerung_node: str = "Auftragssteuerung_MES"
    ) -> int:
        kopf = self._get_child(root_node, kopf_node)
        return self.read_values([self._get_child(kopf, auftragssteuerung_node)])[0]

    def read_fields(self, root_node, field_names: list[str]) -> dict[str, Any]:
        nodes = [self._get_child(root_node, name) for name in field_names]
        return dict(zip(field_names, self.read_values(nodes), strict=True))

    def read_anzahl(self, root_node, inhalt_node: str = "Inhalt") -> int:
        inhalt = self._get_child(root_node, inhalt_node)
        return self.read_values([self._get_child(inhalt, "Anzahl")])[0]

    def write_anzahl(self, root_node, value: int, inhalt_node: str = "Inhalt") -> None:
        inhalt = self._get_child(root_node, inhalt_node)
        self._write_field(inhalt, "Anzahl", value)

    def read_status_mes(
        self, root_node, feedback_node: str = "Feedback", status_node: str = "StatusMES"
    ) -> int:
        feedback = self._get_child(root_node, feedback_node)
        return self.read_values([self._get_child(feedback, status_node)])[0]

    def write_auftragssteuerung(
        self, root_node, value: int, kopf_node: str = "Kopf", auftragssteuerung_node: str = "Auftragssteuerung_MES"
    ) -> None:
        kopf = self._get_child(root_node, kopf_node)
        self._write_field(kopf, auftragssteuerung_node, value)

    def clear_product_queue(
        self, root_node, inhalt_node: str = "Inhalt", produktqueue_pattern: str = "Produktqueue[{index}]"
    ) -> None:
        """Clear every exposed slot's MES input fields after confirmed completion.

        Keep PLC-owned tracking/feedback fields untouched. Repeating this after
        a lost response is safe: already cleared fields are only read back.
        """
        inhalt = self._get_child(root_node, inhalt_node)
        container_name = produktqueue_pattern.split("[", 1)[0]
        prefix = f"{container_name}["
        candidates = self.queue_children(inhalt, produktqueue_pattern)
        nested = container_name in self.children_by_name(inhalt)
        slots = []
        for name, child in candidates.items():
            if name.startswith(prefix) and name.endswith("]"):
                index = name[len(prefix):-1]
            elif nested:
                index = name
            else:
                continue
            if index.isdecimal():
                slots.append((int(index), child))
        if not slots:
            raise KeyError("OPC UA product queue has no exposed slots to clear")
        defaults = {"ProduktID": 0, "Produkttext": "", "Seriennummer": 0,
                    "Sequenznummer": 0, "Takt": 0}
        fields = [(name, self._get_child(slot, name), value)
                  for _, slot in sorted(slots, key=lambda item: item[0])
                  for name, value in defaults.items()]
        nodes = [node for _, node, _ in fields]
        current = self._read_data_values(nodes)
        self._variant_types.update((node.nodeid, variant.VariantType)
                                   for node, variant in zip(nodes, current, strict=True))
        prepared = self._prepare_fields(fields)
        self._write_values([write for write, actual in zip(prepared, current, strict=True)
                            if write[1].Value.Value != actual.Value])
        for (node, expected), actual in zip(prepared, self.read_values(nodes), strict=True):
            if actual != expected.Value.Value:
                raise ValueError(f"PLC queue reset readback mismatch at {node.nodeid}")
        logger.info("PLC queue reset (%s): cleared and verified %s slots", root_node, len(slots))

    def queue_children(self, inhalt_node, pattern):
        children = self.children_by_name(inhalt_node)
        container = children.get(pattern.split("[", 1)[0])
        return children if container is None else self.children_by_name(container)

    def _get_product_queue_item(self, inhalt_node, index: int, pattern: str = "Produktqueue[{index}]"):
        name = pattern.format(index=index)
        children = self.children_by_name(inhalt_node)
        if name in children:
            return children[name]
        candidates = self.queue_children(inhalt_node, pattern)
        if candidates is not children:
            for child_name, child in candidates.items():
                if child_name in (str(index), name):
                    return child
        raise KeyError(f"OPC UA product queue slot not found: {name!r} under {inhalt_node.nodeid}")

    @staticmethod
    def _encode_value(value, variant_type):
        if isinstance(value, date) and not isinstance(value, datetime):
            if variant_type == ua.VariantType.UInt16:
                # SIMATIC DATE: unsigned days since 1990-01-01.
                days = (value - date(1990, 1, 1)).days
                if not 0 <= days <= 65378:
                    raise ValueError("SIMATIC DATE must be between 1990-01-01 and 2168-12-31")
                return days
            if variant_type == ua.VariantType.DateTime:
                return datetime(value.year, value.month, value.day)
            raise TypeError(f"Cannot encode a date as OPC UA {variant_type.name}")
        if isinstance(value, dt_time):
            if value.tzinfo is not None:
                raise ValueError("PLC time of day must be a local time without a timezone offset")
            if variant_type == ua.VariantType.UInt32:
                # SIMATIC TIME_OF_DAY: unsigned milliseconds since midnight.
                return ((value.hour * 60 + value.minute) * 60 + value.second) * 1000 + value.microsecond // 1000
            if variant_type == ua.VariantType.DateTime:
                return datetime(1970, 1, 1, value.hour, value.minute, value.second, value.microsecond)
            raise TypeError(f"Cannot encode a time as OPC UA {variant_type.name}")
        return value

    def _prepare_fields(self, fields):
        missing = {node.nodeid: node for _, node, _ in fields if node.nodeid not in self._variant_types}
        variants = self._read_data_values(list(missing.values()))
        self._variant_types.update((node_id, variant.VariantType)
                                   for node_id, variant in zip(missing, variants, strict=True))
        prepared = []
        for opc_name, node, value in fields:
            variant_type = self._variant_types[node.nodeid]
            try:
                if variant_type == ua.VariantType.Null:
                    raise ValueError("OPC UA node has no usable variant type")
                variant = ua.Variant(self._encode_value(value, variant_type), variant_type)
                variant_to_binary(variant)
            except Exception as error:
                raise ValueError(
                    f"Cannot encode PLC field {opc_name!r} as {variant_type.name}: {error}"
                ) from error
            prepared.append((node, ua.DataValue(variant)))
        return prepared

    def _resolve_write_fields(self, fields):
        resolved = []
        for parent, name, value in fields:
            opc_name = self._FIELD_NAME_MAP.get(name, name)
            resolved.append((opc_name, self._get_child(parent, opc_name), value))
        return resolved

    def _write_field(self, parent_node, browse_name: str, value) -> None:
        fields = self._resolve_write_fields([(parent_node, browse_name, value)])
        self._write_values(self._prepare_fields(fields))

    def write_order(
        self,
        root_node,
        order: MESAuftrag,
        auftragsart: int,
        kopf_node: str = "Kopf",
        inhalt_node: str = "Inhalt",
        auftragssteuerung_node: str = "Auftragssteuerung_MES",
        produktqueue_pattern: str = "Produktqueue[{index}]",
    ) -> None:
        kopf_node = self._get_child(root_node, kopf_node)
        inhalt_node = self._get_child(root_node, inhalt_node)
        # Resolve all slots before changing order data, so an oversized queue
        # cannot leave a partially written order on the PLC.
        item_nodes = [
            self._get_product_queue_item(inhalt_node, i, produktqueue_pattern)
            for i in range(len(order.inhalt.Produktqueue))
        ]
        fields = [(kopf_node, name, value) for name, value in order.kopf.model_dump().items()]
        fields.extend([
            (kopf_node, "AuftragsArt", auftragsart),
            (inhalt_node, "Anzahl", len(order.inhalt.Produktqueue)),
            (inhalt_node, "SeriennummerStart", order.inhalt.SeriennummerStart),
        ])

        for item_node, produkt in zip(item_nodes, order.inhalt.Produktqueue):
            for field_name, value in produkt.model_dump().items():
                fields.append((item_node, field_name, value))

        fields.append((kopf_node, auftragssteuerung_node, 1))
        prepared = self._prepare_fields(self._resolve_write_fields(fields))
        identities = [(index, name, self._get_child(item_node, name), getattr(produkt, name))
                      for index, (item_node, produkt) in enumerate(zip(item_nodes, order.inhalt.Produktqueue))
                      for name in ("ProduktID", "Seriennummer")]
        count_node = self._get_child(inhalt_node, "Anzahl")
        self._write_values(prepared[:-1])

        # Verify the requested quantity and identities before triggering any
        # physical movement. Do not clear unused slots or PLC/HMI-owned fields.
        actual_count, *actual_ids = self.read_values([count_node, *(item[2] for item in identities)])
        if actual_count != len(item_nodes):
            raise ValueError(f"PLC quantity readback mismatch: expected {len(item_nodes)}, got {actual_count}")
        for (index, name, _, expected), actual in zip(identities, actual_ids, strict=True):
            if actual != expected:
                raise ValueError(f"PLC queue[{index}].{name} readback mismatch: expected {expected}, got {actual}")
        logger.info("PLC order (%s): readback verified, Anzahl=%s; sending MES start", root_node, actual_count)
        self._write_values(prepared[-1:])


    async def call_method(self, node_id: str, method: str, args: list[Any]) -> Any:
        pass

    async def call_production_order(self, mes_production_order_node_id: str) -> None:
        pass
