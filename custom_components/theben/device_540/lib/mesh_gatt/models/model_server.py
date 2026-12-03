import logging

logger = logging.getLogger(__name__)


class ModelServer:
    """Generic parser for a server model's status messages.

    Subclasses implement :meth:`parse` and are registered with the access
    dispatcher under their status opcode. :meth:`handle` matches the dispatch
    signature ``handler(access_message, context)``.
    """

    def parse(self, parameters: bytearray) -> dict:
        raise NotImplementedError

    def handle(self, access_message, context) -> dict:
        result = self.parse(access_message.parameters)
        result['src'] = access_message.src.hex()
        notify = getattr(context, 'notify_status', None)
        if notify is not None:
            notify(result)
        else:
            context.last_status = result
        logger.info("%s: %s", self.__class__.__name__, result)
        return result
