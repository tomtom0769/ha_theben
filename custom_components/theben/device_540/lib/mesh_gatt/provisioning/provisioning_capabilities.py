

class ProvisioningCapabilities():
    
    def __init__(self, data: bytearray):
        if len(data) != 11:
            raise ValueError(f"provisioning capabilities must be 11 bytes, got {len(data)}")
        self.data = data
        self.number_of_elements = data[0]
        self.algorithms = int.from_bytes(bytes=data[1:3], byteorder='big')
        self.public_key_type = data[3]
        self.static_oob_type = data[4]
        self.output_oob_size = data[5]
        self.output_oob_action = int.from_bytes(bytes=data[6:8], byteorder='big')
        self.input_oob_size = data[8]
        self.input_oob_action = int.from_bytes(bytes=data[9:11], byteorder='big')

