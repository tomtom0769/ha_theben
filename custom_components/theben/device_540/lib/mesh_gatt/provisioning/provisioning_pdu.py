from mesh_gatt.proxy.proxy_pdu import ProxyPdu


class ProvisioningPdu(ProxyPdu):
    TYPE_INVITE = 0
    TYPE_CAPABILITIES = 1
    TYPE_START = 2
    TYPE_PUBLIC_KEY = 3
    TYPE_INPUT_COMPLETE = 4
    TYPE_CONFIRMATION = 5
    TYPE_RANDOM = 6
    TYPE_DATA = 7
    TYPE_COMPLETE = 8
    TYPE_FAILED = 9

    def __init__(self, type: int, parameters: bytearray):
        self.type = type
        self.parameters = bytearray(parameters)
        data = bytearray(type.to_bytes(1, 'big')) + self.parameters
        super().__init__(sar=ProxyPdu.SAR_COMPLETE_MESSAGE, msg_type=ProxyPdu.TYPE_PROVISIONING, data=data)

    def segments(self, mtu: int) -> list:
        return ProxyPdu.segment(
            msg_type=ProxyPdu.TYPE_PROVISIONING,
            data=self.data,
            mtu=mtu,
        )

class ProvPduInvite(ProvisioningPdu):

    def __init__(self, attention_duration: int):
        parameters = bytearray()
        parameters += bytearray(attention_duration.to_bytes(1, 'big'))
        super().__init__(type=ProvisioningPdu.TYPE_INVITE, parameters=parameters)

class ProvPduStart(ProvisioningPdu):

    ELLIPTIC_CURVE = 0

    OOB_PUBLIC_KEY_NOT_USED = 0
    OOB_PUBLIC_KEY_USED = 1

    NO_OOB = 0
    STATIC_OOB = 1
    OUTPUT_OOB = 2
    INPUT_OOB = 3

    def __init__(self, 
                 algorithm: int, 
                 public_key: int, 
                 authentication_method: int, 
                 authentication_action: int, 
                 authentication_size: int):
        parameters = bytearray()
        parameters += bytearray(algorithm.to_bytes(1, 'big'))
        parameters += bytearray(public_key.to_bytes(1, 'big'))
        parameters += bytearray(authentication_method.to_bytes(1, 'big'))
        parameters += bytearray(authentication_action.to_bytes(1, 'big'))
        parameters += bytearray(authentication_size.to_bytes(1, 'big'))
        super().__init__(type=ProvisioningPdu.TYPE_START, parameters=parameters)

class ProvPduPublicKey(ProvisioningPdu):

    def __init__(self, public_key: bytearray):
        parameters = bytearray()
        parameters += public_key
        super().__init__(type=ProvisioningPdu.TYPE_PUBLIC_KEY, parameters=parameters)

class ProvPduConfirmation(ProvisioningPdu):

    def __init__(self, confirmation: bytearray):
        parameters = bytearray()
        parameters += confirmation
        super().__init__(type=ProvisioningPdu.TYPE_CONFIRMATION, parameters=parameters)

class ProvPduRandom(ProvisioningPdu):

    def __init__(self, random: bytearray):
        parameters = bytearray()
        parameters += random
        super().__init__(type=ProvisioningPdu.TYPE_RANDOM, parameters=parameters)

class ProvPduData(ProvisioningPdu):

    def __init__(self, enc_data: bytearray, mic: bytearray):
        parameters = bytearray()
        parameters += enc_data
        parameters += mic
        super().__init__(type=ProvisioningPdu.TYPE_DATA, parameters=parameters)

