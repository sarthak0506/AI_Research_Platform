"""One place to build Valkey clients.

valkey-py 6.x defaults to a 5 s socket timeout, shorter than the blocking stream reads this app
makes (worker job claims 5 s, SSE 15 s). The read timeout must exceed every ``block`` we use.
"""

from valkey.asyncio import Valkey

from app.core.settings import Settings

SOCKET_TIMEOUT_S = 30.0  # > longest XREAD/XREADGROUP block (15 s)


def make_valkey(settings: Settings) -> "Valkey":
    return Valkey(
        host=settings.VALKEY_HOST,
        port=settings.VALKEY_PORT,
        db=settings.VALKEY_DB_APP,
        password=settings.VALKEY_PASSWORD.get_secret_value(),
        decode_responses=True,
        socket_timeout=SOCKET_TIMEOUT_S,
        socket_connect_timeout=5.0,
        health_check_interval=30,
    )
