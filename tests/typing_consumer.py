"""Static consumer contract; checked against the installed wheel outside the checkout."""

from pathlib import Path
from typing import assert_type

from pysona import Account, AsyncSona, Sona, SonaBatchResult, SonaError, SonaResult


def sync_consumer() -> None:
    """Verify public synchronous types without executing synthesis."""
    client = Sona.connect("test-key", voice="test-voice")
    assert_type(client, Sona)
    assert_type(client.enqueue("Hello", Path("test.mp3")), str)
    assert_type(client.synthesize("Hello", Path("test.mp3")), SonaResult)
    assert_type(client.account(), Account | SonaError)
    assert_type(client.wait(), SonaBatchResult)


async def async_consumer() -> None:
    """Verify public asynchronous types without executing synthesis."""
    client = AsyncSona.connect("test-key", voice="test-voice")
    assert_type(client, AsyncSona)
    assert_type(client.enqueue("Hello", Path("test.mp3")), str)
    assert_type(await client.synthesize("Hello", Path("test.mp3")), SonaResult)
    assert_type(await client.account(), Account | SonaError)
    assert_type(await client.wait(), SonaBatchResult)
