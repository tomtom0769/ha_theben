

class MeshBeacon():

    def __init__(self, data: bytearray):
        if len(data) != 22:
            raise ValueError(f"invalid beacon length: {len(data)}")
        if data[0] != 0x01:
            raise ValueError("not a secure network beacon")
        self.flags = data[1:2]
        self.network_id = data[2:10]
        self.iv_index = data[10:14]
        self.authentication_value = data[14:22]

