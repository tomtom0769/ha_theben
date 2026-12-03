import logging

from mesh_gatt.models.model_server import ModelServer

logger = logging.getLogger(__name__)


class HealthServer(ModelServer):
    """Health Server model (SIG 0x0002) status parsing.
    The Health Server has several status messages (Current Status, Fault
    Status, Period Status, Attention Status), so :meth:`handle` dispatches by
    opcode instead of using a single :meth:`parse`.
    """
    OPCODE_CURRENT_STATUS = 0x04
    OPCODE_FAULT_STATUS = 0x05
    OPCODE_PERIOD_STATUS = 0x8037
    OPCODE_ATTENTION_STATUS = 0x803B
    def handle(self, access_message, context) -> dict:
        opcode = access_message.opcode
        if opcode in (self.OPCODE_CURRENT_STATUS, self.OPCODE_FAULT_STATUS):
            result = self._parse_health_status(access_message.parameters)
        elif opcode == self.OPCODE_PERIOD_STATUS:
            result = {'fast_period_divisor': access_message.parameters[0]}
        elif opcode == self.OPCODE_ATTENTION_STATUS:
            result = {'attention': access_message.parameters[0]}
        else:
            return None
        logger.info(f"{self.__class__.__name__}: {result}")
        return result
    @staticmethod
    def _parse_health_status(parameters: bytearray) -> dict:
        test_id = parameters[0]
        company_id = int.from_bytes(parameters[1:3], 'little')
        faults = list(parameters[3:])
        return {'test_id': test_id, 'company_id': company_id, 'faults': faults}