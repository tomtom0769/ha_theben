from mesh_gatt.common.cypher_tools import CypherTools

import logging

logger = logging.getLogger(__name__)


class NetworkLayer:

    def __init__(self, context) -> None:
        self._ctx = context

    def tx(self,
           lower_transport_pdu: bytearray,
           dst: bytearray,
           src: bytearray,
           seq: bytearray,
           ctl: int = 0,
           ttl: int = 5,
           proxy_bearer: bool = False) -> bytearray:

        nid, encryption_key, privacy_key = \
            CypherTools.nid_encryption_key_privacy_key(
                net_key=self._ctx.net_key
            )

        net_mic_len = 8 if ctl == 1 else 4

        if proxy_bearer:
            # Proxy Configuration messages are encrypted with the proxy
            # nonce (nonce type 0x03) — see mesh_stack._ensure_proxy_filter.
            nonce = CypherTools.enc_nonce_proxy(
                seq=seq,
                src=src,
                iv_index=self._ctx.iv_index
            )
        else:
            nonce = CypherTools.enc_nonce_net(
                ctl=ctl,
                ttl=ttl,
                seq=seq,
                src=src,
                iv_index=self._ctx.iv_index
            )

        network_plaintext = bytearray()
        network_plaintext += dst
        network_plaintext += lower_transport_pdu

        encrypted_network_payload = CypherTools.enc_aes_ccm(
            data=network_plaintext,
            nonce=nonce,
            key=encryption_key,
            tag_length=net_mic_len
        )

        ctl_ttl_seq_src = bytearray()
        ctl_ttl_seq_src += bytearray([((ctl << 7) | ttl) & 0xFF])
        ctl_ttl_seq_src += seq
        ctl_ttl_seq_src += src

        privacy_random = encrypted_network_payload[0:7]

        pecb_input = bytearray()
        pecb_input += b'\x00\x00\x00\x00\x00'
        pecb_input += self._ctx.iv_index
        pecb_input += privacy_random

        pecb = CypherTools.enc_aes_ecb_block(
            data=pecb_input,
            key=privacy_key
        )

        obfuscated_ctl_ttl_seq_src = bytearray(
            ctl_ttl_seq_src[i] ^ pecb[i]
            for i in range(6)
        )

        ivi = self._ctx.iv_index[-1] & 0x01
        ivi_nid = ((ivi << 7) | nid) & 0xFF

        network_pdu = bytearray()
        network_pdu += bytearray([ivi_nid])
        network_pdu += obfuscated_ctl_ttl_seq_src
        network_pdu += encrypted_network_payload

        return network_pdu

    def rx(self, network_pdu: bytearray, proxy_bearer: bool = False) -> dict:
        nid, encryption_key, privacy_key = \
            CypherTools.nid_encryption_key_privacy_key(
                net_key=self._ctx.net_key
            )

        ivi_nid = network_pdu[0]
        ivi = (ivi_nid >> 7) & 0x01
        rx_nid = ivi_nid & 0x7F
        if rx_nid != nid:
            logger.debug("network PDU dropped: NID mismatch (rx=%02x ours=%02x)", rx_nid, nid)
            return None

        obfuscated_ctl_ttl_seq_src = network_pdu[1:7]
        encrypted_network_payload = network_pdu[7:]
        privacy_random = encrypted_network_payload[0:7]

        pecb_input = bytearray()
        pecb_input += b'\x00\x00\x00\x00\x00'
        pecb_input += self._ctx.iv_index
        pecb_input += privacy_random

        pecb = CypherTools.enc_aes_ecb_block(
            data=pecb_input,
            key=privacy_key
        )

        ctl_ttl_seq_src = bytearray(
            obfuscated_ctl_ttl_seq_src[i] ^ pecb[i]
            for i in range(6)
        )

        ctl_ttl = ctl_ttl_seq_src[0]
        ctl = (ctl_ttl >> 7) & 0x01
        ttl = ctl_ttl & 0x7F
        seq = ctl_ttl_seq_src[1:4]
        src = ctl_ttl_seq_src[4:6]

        net_mic_len = 8 if ctl == 1 else 4

        if proxy_bearer:
            # Incoming Proxy Configuration messages (Filter Status etc.) are
            # encrypted with the proxy nonce (nonce type 0x03).
            nonce = CypherTools.enc_nonce_proxy(
                seq=seq,
                src=src,
                iv_index=self._ctx.iv_index
            )
        else:
            nonce = CypherTools.enc_nonce_net(
                ctl=ctl,
                ttl=ttl,
                seq=seq,
                src=src,
                iv_index=self._ctx.iv_index
            )

        try:
            decrypted = CypherTools.dec_aes_ccm(
                data=encrypted_network_payload,
                nonce=nonce,
                key=encryption_key,
                tag_length=net_mic_len
            )
        except CypherTools.MeshCryptoError:
            logger.info("network PDU dropped: MIC verification failed (unknown net key?)")
            return None

        dst = decrypted[0:2]
        lower_transport_pdu = decrypted[2:]

        return {
            'ivi': ivi,
            'nid': rx_nid,
            'ctl': ctl,
            'ttl': ttl,
            'seq': seq,
            'src': src,
            'dst': dst,
            'lower_transport_pdu': lower_transport_pdu,
        }