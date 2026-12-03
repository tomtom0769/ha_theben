from mesh_gatt.proxy.proxy_protocol import ProvState


class ProvisioningContext:

    def __init__(self):
        self.private_key_raw = bytearray()
        self.public_key_raw = bytearray()
        self.public_key_peer_raw = bytearray()
        self.ecdh_secret = bytearray()
        self.invite_value = bytearray()
        self.start_value = bytearray()
        self.auth_value = bytearray()
        self.random_value = bytearray()
        self.random_value_peer = bytearray()
        self.capabilities = bytearray()
        self.confirmation_inputs = bytearray()
        self.confirmation_salt = bytearray()
        self.confirmation_value = bytearray()
        self.confirmation_value_peer = bytearray()
        self.provisioning_salt = bytearray()
        self.session_key = bytearray()
        self.session_nonce = bytearray()
        self.state = ProvState.IDLE

    def to_dict(self) -> dict:
        return self.__dict__