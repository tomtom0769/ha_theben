from mesh_gatt.access.access_opcode import encode_access_opcode
from mesh_gatt.models.models import find_model_address


class ModelClient:
    """Generic client for a mesh model (SIG or vendor).

    Subclasses add named methods that call :meth:`send` with the model's
    opcode and parameters. Each instance owns its own transaction ID (TID),
    incremented per SET / SET_UNACK message.
    """

    def __init__(self, stack, model_id: int, *, use_app_key: bool = True):
        self._stack = stack
        self._model_id = model_id
        self._use_app_key = use_app_key
        self._tid = 0

    def _next_tid(self) -> int:
        self._tid = (self._tid + 1) & 0xFF
        return self._tid

    def _dst(self) -> bytearray:
        address = find_model_address(self._stack.context, self._model_id)
        if address is None:
            # Without composition data (e.g. after importing a TPF file), fall
            # back to the active node's primary element address.
            address = self._stack.context.unicast_address
        if address is None:
            raise ValueError(
                f"model 0x{self._model_id:04X} not found and no active node address"
            )
        return address

    async def send(
        self,
        opcode: int,
        parameters: bytearray = bytearray(),
        *,
        use_app_key: bool = None,
        ttl: int = 5,
        dst: bytearray = None,
    ) -> None:
        access_payload = encode_access_opcode(opcode)
        access_payload += bytearray(parameters)
        await self._stack.send_access(
            access_payload=access_payload,
            dst=dst if dst is not None else self._dst(),
            src=self._stack.context.own_address,
            use_app_key=self._use_app_key if use_app_key is None else use_app_key,
            ttl=ttl,
        )

