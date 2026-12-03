import logging

from mesh_gatt.models.models import Models
from mesh_gatt.models.model_client import ModelClient
from mesh_gatt.models.model_server import ModelServer

logger = logging.getLogger(__name__)


class GenericOnOffClient(ModelClient):
    OPCODE_GET = 0x8201
    OPCODE_SET = 0x8202
    OPCODE_SET_UNACK = 0x8203

    def __init__(self, stack):
        super().__init__(stack, Models.GENERIC_ONOFF_SERVER)

    async def get(self) -> None:
        await self.send(self.OPCODE_GET)

    async def set(self, onoff: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET, self._set_params(onoff, transition_time, delay))

    async def set_unack(self, onoff: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET_UNACK, self._set_params(onoff, transition_time, delay))

    async def set_group(self, onoff: int, group: bytearray, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET, self._set_params(onoff, transition_time, delay), dst=group)

    async def set_group_unack(self, onoff: int, group: bytearray, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET_UNACK, self._set_params(onoff, transition_time, delay), dst=group)

    def _set_params(self, onoff, transition_time, delay) -> bytearray:
        params = bytearray([onoff & 0x01, self._next_tid()])
        if transition_time is not None and delay is not None:
            params += bytearray([transition_time & 0xFF, delay & 0xFF])
        return params


class GenericOnOffServer(ModelServer):
    OPCODE_STATUS = 0x8204

    def parse(self, parameters: bytearray) -> dict:
        status = {'present_onoff': parameters[0]}
        if len(parameters) == 3:
            status['target_onoff'] = parameters[1]
            status['remaining_time'] = parameters[2]
        return status


class GenericLevelClient(ModelClient):
    OPCODE_GET = 0x8205
    OPCODE_SET = 0x8206
    OPCODE_SET_UNACK = 0x8207

    def __init__(self, stack):
        super().__init__(stack, Models.GENERIC_LEVEL_SERVER)

    async def get(self) -> None:
        await self.send(self.OPCODE_GET)

    async def set(self, level: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET, self._set_params(level, transition_time, delay))

    async def set_unack(self, level: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET_UNACK, self._set_params(level, transition_time, delay))

    async def set_group(self, level: int, group: bytearray, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET, self._set_params(level, transition_time, delay), dst=group)

    async def set_group_unack(self, level: int, group: bytearray, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET_UNACK, self._set_params(level, transition_time, delay), dst=group)

    def _set_params(self, level, transition_time, delay) -> bytearray:
        params = bytearray()
        params += level.to_bytes(2, 'little', signed=True)
        params += bytearray([self._next_tid()])
        if transition_time is not None and delay is not None:
            params += bytearray([transition_time & 0xFF, delay & 0xFF])
        return params


class GenericLevelServer(ModelServer):
    OPCODE_STATUS = 0x8208

    def parse(self, parameters: bytearray) -> dict:
        status = {
            'present_level': int.from_bytes(parameters[0:2], 'little', signed=True)
        }
        if len(parameters) == 5:
            status['target_level'] = int.from_bytes(parameters[2:4], 'little', signed=True)
            status['remaining_time'] = parameters[4]
        return status


class GenericDefaultTransitionTimeClient(ModelClient):
    OPCODE_GET = 0x820D
    OPCODE_SET = 0x820E
    OPCODE_SET_UNACK = 0x820F

    def __init__(self, stack):
        super().__init__(stack, Models.GENERIC_DEFAULT_TRANSITION_TIME_SERVER)

    def get(self) -> None:
        self.send(self.OPCODE_GET)

    async def set(self, transition_time: int) -> None:
        await self.send(self.OPCODE_SET, bytearray([transition_time & 0xFF, self._next_tid()]))

    async def set_unack(self, transition_time: int) -> None:
        await self.send(self.OPCODE_SET_UNACK, bytearray([transition_time & 0xFF, self._next_tid()]))


class GenericDefaultTransitionTimeServer(ModelServer):
    OPCODE_STATUS = 0x8210

    def parse(self, parameters: bytearray) -> dict:
        return {'transition_time': parameters[0]}


class GenericPowerOnOffClient(ModelClient):
    OPCODE_GET = 0x8211
    OPCODE_SET = 0x8212
    OPCODE_SET_UNACK = 0x8213

    def __init__(self, stack):
        super().__init__(stack, Models.GENERIC_POWER_ONOFF_SERVER)

    async def get(self) -> None:
        await self.send(self.OPCODE_GET)

    async def set(self, on_power_up: int) -> None:
        await self.send(self.OPCODE_SET, bytearray([on_power_up & 0xFF, self._next_tid()]))

    async def set_unack(self, on_power_up: int) -> None:
        await self.send(self.OPCODE_SET_UNACK, bytearray([on_power_up & 0xFF, self._next_tid()]))


class GenericPowerOnOffServer(ModelServer):
    OPCODE_STATUS = 0x8214

    def parse(self, parameters: bytearray) -> dict:
        return {'on_power_up': parameters[0]}


class GenericPowerLevelClient(ModelClient):
    OPCODE_GET = 0x8215
    OPCODE_SET = 0x8216
    OPCODE_SET_UNACK = 0x8217

    def __init__(self, stack):
        super().__init__(stack, Models.GENERIC_POWER_LEVEL_SERVER)

    async def get(self) -> None:
        await self.send(self.OPCODE_GET)

    async def set(self, power: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET, self._set_params(power, transition_time, delay))

    async def set_unack(self, power: int, transition_time: int = None, delay: int = None) -> None:
        await self.send(self.OPCODE_SET_UNACK, self._set_params(power, transition_time, delay))

    def _set_params(self, power, transition_time, delay) -> bytearray:
        params = bytearray()
        params += power.to_bytes(2, 'little')
        params += bytearray([self._next_tid()])
        if transition_time is not None and delay is not None:
            params += bytearray([transition_time & 0xFF, delay & 0xFF])
        return params


class GenericPowerLevelServer(ModelServer):
    OPCODE_STATUS = 0x8218

    def parse(self, parameters: bytearray) -> dict:
        status = {'present_power': int.from_bytes(parameters[0:2], 'little')}
        if len(parameters) == 5:
            status['target_power'] = int.from_bytes(parameters[2:4], 'little')
            status['remaining_time'] = parameters[4]
        return status
