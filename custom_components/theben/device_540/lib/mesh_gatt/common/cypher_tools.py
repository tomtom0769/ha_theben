import os
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.exceptions import InvalidSignature, InvalidKey, InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import cmac, hashes
from cryptography.hazmat.primitives.ciphers import algorithms, Cipher, modes
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption, load_der_private_key, load_der_public_key, load_pem_private_key, load_pem_public_key


class MeshCryptoError(Exception):
    """Raised when decryption/authentication of a network payload fails."""


class CypherTools(object):

    PRIVATE_BYTES_START = 36
    PRIVATE_BYTES_END = PRIVATE_BYTES_START + 32

    @staticmethod
    def gen_key_pair() -> dict:
        private_key = ec.generate_private_key(curve=ec.SECP256R1(), backend=default_backend())
        # private_key_pem = private_key.private_bytes(encoding=Encoding.PEM, format=PrivateFormat.PKCS8, encryption_algorithm=NoEncryption())

        public_key = private_key.public_key()
        # public_key_pem = public_key.public_bytes(encoding=Encoding.PEM, format=PublicFormat.SubjectPublicKeyInfo)

        private_key_raw = bytearray(CypherTools.private_key_to_raw(private_key=private_key))
        public_key_raw = bytearray(CypherTools.public_key_to_raw(public_key=public_key))

        assert(len(private_key_raw) == 32)
        assert(len(public_key_raw) == 64)

        return {
                'private_key_raw': private_key_raw,
                'public_key_raw': public_key_raw
            }

    @staticmethod
    def raw_to_public_key(public_bytes: bytearray) -> ec.EllipticCurvePublicKey:
        assert(len(public_bytes) == 64)
        der_start = "3059301306072a8648ce3d020106082a8648ce3d03010703420004"
        key = bytes.fromhex(der_start)
        key += public_bytes
        public_key = load_der_public_key(key, backend=default_backend())
        return public_key

    @staticmethod
    def raw_to_private_key(private_bytes: bytearray) -> ec.EllipticCurvePrivateKey:
        assert(len(private_bytes) == 32)
        private_bytes_int = int.from_bytes(bytes=private_bytes, byteorder='big')
        private_key = ec.derive_private_key(private_value=private_bytes_int, curve=ec.SECP256R1(), backend=default_backend())
        return private_key

    @staticmethod
    def public_key_to_raw(public_key: ec.EllipticCurvePublicKey) -> bytes:
        public_key_der = public_key.public_bytes(encoding=Encoding.DER, format=PublicFormat.SubjectPublicKeyInfo)
        # Public key is the last 64 bytes of the formatted key.
        return public_key_der[len(public_key_der) - 64:]

    @staticmethod
    def private_key_to_raw(private_key: ec.EllipticCurvePrivateKey) -> bytes:
        private_key_pkcs8 = private_key.private_bytes(encoding=Encoding.DER, format=PrivateFormat.PKCS8, encryption_algorithm=NoEncryption())
        # Key is serialized in the PKCS8 format, but we need the raw key bytestring
        # The raw key is found from byte 36 to 68 in the formatted key.
        return private_key_pkcs8[CypherTools.PRIVATE_BYTES_START:CypherTools.PRIVATE_BYTES_END]

    @staticmethod
    def ecdh_secret(private_key_raw: bytearray, public_key_peer_raw: bytearray) -> bytearray:
        private_key = CypherTools.raw_to_private_key(private_bytes=private_key_raw)
        public_key_peer = CypherTools.raw_to_public_key(public_bytes=public_key_peer_raw)
        ecdh = private_key.exchange(algorithm=ec.ECDH(), peer_public_key=public_key_peer)
        return ecdh
    
    @staticmethod
    def enc_aes_cmac(data: bytearray, key: bytearray) -> bytearray:
        '''see: https://cryptography.io/en/latest/hazmat/primitives/mac/cmac/'''
        c = cmac.CMAC(algorithm=algorithms.AES(key=key))
        c.update(data=data)
        return c.finalize()
    
    @staticmethod
    def verify_aes_cmac(data: bytearray, key: bytearray, signature: bytearray) -> bool:
        '''see: https://cryptography.io/en/latest/hazmat/primitives/mac/cmac/'''
        c = cmac.CMAC(algorithm=algorithms.AES(key=key))
        c.update(data=data)
        try:
            c.verify(signature=signature)
            return True
        except InvalidSignature:
            return False
    
    @staticmethod
    def enc_aes_ccm(data: bytearray, nonce: bytearray, key: bytearray, tag_length: int = 8) -> bytearray:
        '''see: https://cryptography.io/en/latest/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESCCM'''
        aesccm = AESCCM(key=key, tag_length=tag_length)
        return aesccm.encrypt(nonce=nonce, data=data, associated_data=None)

    @staticmethod
    def dec_aes_ccm(data: bytearray, nonce: bytearray, key: bytearray, tag_length: int = 4) -> bytearray:
        aesccm = AESCCM(key=bytes(key), tag_length=tag_length)
        try:
            return bytearray(aesccm.decrypt(nonce=bytes(nonce), data=bytes(data), associated_data=None))
        except InvalidTag:
            raise MeshCryptoError("authentication failed")

    @staticmethod
    def enc_aes_ecb_block(data: bytearray, key: bytearray) -> bytearray:
        if len(data) != 16:
            raise ValueError("AES-ECB block must be exactly 16 bytes")
        cipher = Cipher(algorithms.AES(bytes(key)), modes.ECB(), backend=default_backend())
        encryptor = cipher.encryptor()
        return bytearray(encryptor.update(bytes(data)) + encryptor.finalize())

    @staticmethod
    def s1_salt(data: bytearray) -> bytearray:
        key = b'\x00' * 16
        return CypherTools.enc_aes_cmac(data=data, key=key)
    
    @staticmethod
    def confirmation_salt(confirmation_inputs: bytearray) -> bytearray:
        '''ConfirmationSalt = s1(ConfirmationInputs)'''
        return CypherTools.s1_salt(data=confirmation_inputs)
    
    @staticmethod
    def confirmation_key(salt: bytearray, secret: bytearray) -> bytearray:
        '''ConfirmationKey = k1(ECDHSecret, ConfirmationSalt, "prck")'''
        tmp = CypherTools.enc_aes_cmac(data=secret, key=salt)
        return CypherTools.enc_aes_cmac(data=b'prck', key=tmp)
    
    @staticmethod
    def confirmation_value(random: bytearray, auth: bytearray, confirmation_key: bytearray) -> bytearray:
        '''ConfirmationProvisioner = AES-CMAC_ConfirmationKey(RandomProvisioner || AuthValue)'''
        return CypherTools.enc_aes_cmac(data=random+auth, key=confirmation_key)
    
    @staticmethod
    def provisioning_salt(confirmation_salt: bytearray, random_provisioner: bytearray, random_device: bytearray) -> bytearray:
        '''ProvisioningSalt = s1(ConfirmationSalt || RandomProvisioner || RandomDevice)'''
        return CypherTools.s1_salt(data=confirmation_salt+random_provisioner+random_device)
    
    @staticmethod
    def session_key(salt: bytearray, secret: bytearray) -> bytearray:
        '''SessionKey = k1(ECDHSecret, ProvisioningSalt, “prsk”)'''
        tmp = CypherTools.enc_aes_cmac(data=secret, key=salt)
        return CypherTools.enc_aes_cmac(data=b'prsk', key=tmp)
    
    @staticmethod
    def device_key(salt: bytearray, secret: bytearray) -> bytearray:
        '''DeviceKey = k1(ECDHSecret, ProvisioningSalt, “prdk”)'''
        tmp = CypherTools.enc_aes_cmac(data=secret, key=salt)
        return CypherTools.enc_aes_cmac(data=b'prdk', key=tmp)
    
    @staticmethod
    def session_nonce(salt: bytearray, secret: bytearray) -> bytearray:
        '''SessionNonce = k1(ECDHSecret, ProvisioningSalt, “prsn”)'''
        tmp = CypherTools.enc_aes_cmac(data=secret, key=salt)
        return CypherTools.enc_aes_cmac(data=b'prsn', key=tmp)[-13:]
    
    @staticmethod
    def enc_provisioning_data(net_key: bytearray,
                              key_index: bytearray,
                              flags: bytearray,
                              iv_index: bytearray,
                              unicast_address: bytearray,
                              session_key: bytearray,
                              session_nonce: bytearray) -> tuple:
        '''Provisioning Data = Network Key || Key Index || Flags || IV Index || Unicast Address'''
        data = net_key + key_index + flags + iv_index + unicast_address
        '''Encrypted Provisioning Data, Provisioning Data MIC = AES-CCM (SessionKey, SessionNonce, Provisioning Data)'''
        enc_data = CypherTools.enc_aes_ccm(data=data, nonce=session_nonce, key=session_key)
        return (enc_data[0:25], enc_data[25:])
    
    @staticmethod
    def application_key_aid(app_key: bytearray) -> int:
        '''3.8.2.8  k4 derivation function'''
        salt = CypherTools.s1_salt(data=b'smk4')
        '''T = AES-CMAC SALT  (N)'''
        t = CypherTools.enc_aes_cmac(data=app_key, key=salt)
        '''K4(N) = AES-CMAC T  ( “id6” || 0x01 ) mod 2 6  (least significant 6 bits)'''
        k3 = CypherTools.enc_aes_cmac(data=b'id6' + b'\x01', key=t)
        return k3[-1:][0] & 0x3F
    
    @staticmethod
    def nid_encryption_key_privacy_key(net_key: bytearray) -> tuple:
        '''3.8.2.6  k2 network key material derivation function'''
        salt = CypherTools.s1_salt(data=b'smk2')
        '''T = AES-CMAC SALT  (N) '''
        t = CypherTools.enc_aes_cmac(data=net_key, key=salt)
        '''T0 = empty string (zero length)'''
        '''T1 = AES-CMAC T  (T0 || P || 0x01)'''
        t1 = CypherTools.enc_aes_cmac(data=b'\x00' + b'\x01', key=t)
        '''T2 = AES-CMAC T  (T1 || P || 0x02)'''
        t2 = CypherTools.enc_aes_cmac(data=t1 + b'\x00' + b'\x02', key=t)
        '''T3 = AES-CMAC T  (T2 || P || 0x03)'''
        t3 = CypherTools.enc_aes_cmac(data=t2 + b'\x00' + b'\x03', key=t)
        nid = t1[-1:][0] & 0x7F
        return (nid, t2, t3)
    
    @staticmethod
    def network_id(net_key: bytearray) -> bytearray:
        '''3.8.2.7  k3 derivation function'''
        salt = CypherTools.s1_salt(data=b'smk3')
        '''T = AES-CMAC SALT  (N)'''
        t = CypherTools.enc_aes_cmac(data=net_key, key=salt)
        '''k3(N) = AES-CMAC T  ( “id64” || 0x01 ) mod 2 64 (least significant 8 bytes)'''
        k3 = CypherTools.enc_aes_cmac(data=b'id64' + b'\x01', key=t)
        return k3[-8:]
    
    @staticmethod
    def identity_key(net_key: bytearray) -> bytearray:
        salt = CypherTools.s1_salt(data=b'nkik')
        '''IdentityKey = k1 (NetKey, salt, P), P = “id128” || 0x01'''
        tmp = CypherTools.enc_aes_cmac(data=net_key, key=salt)
        return CypherTools.enc_aes_cmac(data=b'id128' + b'\x01', key=tmp)
    
    @staticmethod
    def beacon_key(net_key: bytearray) -> bytearray:
        salt = CypherTools.s1_salt(data=b'nkbk')
        '''BeaconKey = k1 (NetKey, salt, P), P = “id128” || 0x01'''
        tmp = CypherTools.enc_aes_cmac(data=net_key, key=salt)
        return CypherTools.enc_aes_cmac(data=b'id128' + b'\x01', key=tmp)
    
    @staticmethod
    def authentication_value(net_key: bytearray, flags: bytearray, network_id: bytearray, iv_index: bytearray) -> bytearray:
        '''Authentication Value = AES-CMAC BeaconKey  (Flags || Network ID || IV Index) [0–7]'''
        beacon_key = CypherTools.beacon_key(net_key=net_key)
        tmp = CypherTools.enc_aes_cmac(data=flags+network_id+iv_index, key=beacon_key)
        return tmp[0:8]
    
    @staticmethod
    def enc_nonce_net(ctl: int, ttl: int, seq: bytearray, src: bytearray, iv_index: bytearray) -> bytearray:
        nonce = bytearray()
        nonce.append(0x00)
        ctl_ttl = ((ctl << 7) + ttl) & 0xFF
        nonce.append(ctl_ttl)
        nonce += seq
        nonce += src
        nonce += b'\x00\x00'
        nonce += iv_index
        if len(nonce) != 13:
            raise ValueError("nonce must be exactly 13 bytes")
        return nonce

    @staticmethod
    def enc_nonce_proxy(seq: bytearray, src: bytearray, iv_index: bytearray) -> bytearray:
        """Proxy nonce (Mesh spec 3.8.7.2.4, nonce type 0x03).

        Used for network PDUs carrying Proxy Configuration messages
        (CTL=1, dst = unassigned address). Same layout as the network
        nonce but without the CTL/TTL byte: [0x03][pad][seq][src][pad][iv].
        """
        nonce = bytearray()
        nonce.append(0x03)
        nonce.append(0x00)
        nonce += seq
        nonce += src
        nonce += b'\x00\x00'
        nonce += iv_index
        if len(nonce) != 13:
            raise ValueError("nonce must be exactly 13 bytes")
        return nonce
    
    @staticmethod
    def enc_nonce_app(aszmic: int, seq: bytearray, src: bytearray, dest: bytearray, iv_index: bytearray) -> bytearray:
        nonce = bytearray()
        nonce.append(0x01)
        nonce.append(aszmic << 7)
        nonce += seq
        nonce += src
        nonce += dest
        nonce += iv_index
        if len(nonce) != 13:
            raise ValueError("nonce must be exactly 13 bytes")
        return nonce
    
    @staticmethod
    def enc_nonce_dev(aszmic: int, seq: bytearray, src: bytearray, dest: bytearray, iv_index: bytearray) -> bytearray:
        nonce = bytearray()
        nonce.append(0x02)
        nonce.append(aszmic << 7)
        nonce += seq
        nonce += src
        nonce += dest
        nonce += iv_index
        if len(nonce) != 13:
            raise ValueError("nonce must be exactly 13 bytes")
        return nonce
