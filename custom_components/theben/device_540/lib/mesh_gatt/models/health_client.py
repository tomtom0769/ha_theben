from mesh_gatt.models.model_client import ModelClient


class HealthClient(ModelClient):
    """Health Client model (SIG 0x0003).

    Sends Health Fault / Period / Attention messages to a Health Server. The
    Health Server is bound to an app key, so messages use the app key by
    default (``use_app_key=True``).
    """

    OPCODE_FAULT_GET = 0x8031
    OPCODE_FAULT_CLEAR = 0x802F
    OPCODE_FAULT_CLEAR_UNACK = 0x8030
    OPCODE_FAULT_TEST = 0x8032
    OPCODE_FAULT_TEST_UNACK = 0x8033
    OPCODE_PERIOD_GET = 0x8034
    OPCODE_PERIOD_SET = 0x8035
    OPCODE_PERIOD_SET_UNACK = 0x8036
    OPCODE_ATTENTION_GET = 0x8038
    OPCODE_ATTENTION_SET = 0x8039
    OPCODE_ATTENTION_SET_UNACK = 0x803A

    def fault_get(self, company_id: int = 0xFFFF) -> None:
        """Request the registered faults. ``0xFFFF`` returns all faults."""
        self.send(self.OPCODE_FAULT_GET, company_id.to_bytes(2, 'little'))

    def fault_clear(self, company_id: int, unack: bool = False) -> None:
        opcode = self.OPCODE_FAULT_CLEAR_UNACK if unack else self.OPCODE_FAULT_CLEAR
        self.send(opcode, company_id.to_bytes(2, 'little'))

    def fault_test(self, test_id: int, company_id: int, unack: bool = False) -> None:
        opcode = self.OPCODE_FAULT_TEST_UNACK if unack else self.OPCODE_FAULT_TEST
        params = bytearray([test_id & 0xFF]) + company_id.to_bytes(2, 'little')
        self.send(opcode, params)

    def period_get(self) -> None:
        self.send(self.OPCODE_PERIOD_GET)

    def period_set(self, fast_period_divisor: int, unack: bool = False) -> None:
        opcode = self.OPCODE_PERIOD_SET_UNACK if unack else self.OPCODE_PERIOD_SET
        self.send(opcode, bytearray([fast_period_divisor & 0xFF]))

    def attention_get(self) -> None:
        self.send(self.OPCODE_ATTENTION_GET)

    def attention_set(self, attention: int, unack: bool = False) -> None:
        opcode = self.OPCODE_ATTENTION_SET_UNACK if unack else self.OPCODE_ATTENTION_SET
        self.send(opcode, bytearray([attention & 0xFF]))
