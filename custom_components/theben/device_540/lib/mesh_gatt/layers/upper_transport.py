from mesh_gatt.common.cypher_tools import CypherTools

import logging

logger = logging.getLogger(__name__)


class UpperTransport:

    def __init__(self, context) -> None:
        self._ctx = context

    def tx(self,
           access_payload: bytearray,
           dst: bytearray,
           src: bytearray,
           seq: bytearray,
           akf: int,
           szmic: int = 0) -> dict:

        if akf == 1:
            if len(self._ctx.app_key) != 16:
                raise ValueError("application key must be 16 bytes")
            aid = CypherTools.application_key_aid(app_key=self._ctx.app_key)
            key = self._ctx.app_key
            nonce = CypherTools.enc_nonce_app(
                aszmic=szmic,
                seq=seq,
                src=src,
                dest=dst,
                iv_index=self._ctx.iv_index,
            )
        else:
            aid = 0
            key = self._ctx.device_key
            nonce = CypherTools.enc_nonce_dev(
                aszmic=szmic,
                seq=seq,
                src=src,
                dest=dst,
                iv_index=self._ctx.iv_index,
            )

        tag_length = 8 if szmic == 1 else 4

        encrypted_upper_transport_pdu = CypherTools.enc_aes_ccm(
            data=access_payload,
            nonce=nonce,
            key=key,
            tag_length=tag_length,
        )

        return {
            'seg': 0,
            'akf': akf,
            'aid': aid,
            'szmic': szmic,
            'data': encrypted_upper_transport_pdu,
        }

    def rx(self, rx_context: dict) -> bytearray | None:
        upper_transport = rx_context['upper_transport']
        seq = upper_transport.get('seqauth_seq', rx_context.get('seq'))
        src = rx_context['src']
        dst = rx_context['dst']

        if upper_transport.get('seg', 0) == 1:
            seq = upper_transport['seqauth_seq']

        if upper_transport['akf'] == 1:
            if len(self._ctx.app_key) != 16:
                logger.info("upper transport PDU dropped: no app key configured")
                return None
            expected_aid = CypherTools.application_key_aid(app_key=self._ctx.app_key)
            if upper_transport['aid'] != expected_aid:
                logger.info(
                    "upper transport PDU dropped: AID mismatch (rx=%02x ours=%02x) — "
                    "publisher uses a different app key",
                    upper_transport['aid'], expected_aid,
                )
                return None
            key = self._ctx.app_key
            nonce = CypherTools.enc_nonce_app(
                aszmic=upper_transport.get('szmic', 0),
                seq=seq,
                src=src,
                dest=dst,
                iv_index=self._ctx.iv_index,
            )
        else:
            key = self._ctx.device_key
            nonce = CypherTools.enc_nonce_dev(
                aszmic=upper_transport.get('szmic', 0),
                seq=seq,
                src=src,
                dest=dst,
                iv_index=self._ctx.iv_index,
            )

        tag_length = 8 if upper_transport.get('szmic', 0) == 1 else 4

        try:
            access_payload = CypherTools.dec_aes_ccm(
                data=upper_transport['data'],
                nonce=nonce,
                key=key,
                tag_length=tag_length,
            )
        except CypherTools.MeshCryptoError:
            logger.info("upper transport PDU dropped: app key decryption failed")
            return None

        return access_payload