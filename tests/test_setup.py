from collections import deque
from types import SimpleNamespace

import pytest

from setup_feed import Feed, decode


@pytest.mark.parametrize("data", [b"null", b"[]", b'{"Channel 1":"zzz"}', b'{"Fused":[null,1,2]}',
                                  b'{"Attitude":[NaN,0,0]}', b'{"key":false}', b'{"key":"a\\nb"}'])
def test_invalid(data):
    with pytest.raises(ValueError):
        decode(data)


def test_request_expiry_and_fragments():
    sent = []
    replies = deque()
    transport = SimpleNamespace(inspect=lambda token: sent.append(token) or True, setup_replies=replies)
    feed = Feed(transport, "Camera")
    feed.update(10)
    replies.append(b"oldnonceC"+bytes([0, 1])+b'{"RGB":"old"}')
    feed.update(10.1)
    assert not feed.rows
    replies.append(sent[-1]+bytes([0, 1])+b'{"RGB":"1 publisher"}')
    feed.update(10.2)
    assert feed.rows == {"RGB": "1 publisher"}
    feed.capture()
    assert sent[-1][-1:] == b"S"
    for idx, data in [(1, b"end\xff\xd9"), (1, b"end\xff\xd9"), (0, b"\xff\xd8begin")]:
        replies.append(sent[-1]+bytes([idx, 2])+data)
    feed.update(10.3)
    assert feed.snapshot == b"\xff\xd8beginend\xff\xd9"
    feed.update(15)
    assert not feed.rows
    feed.update(16.6)
    assert "No reply" in feed.message
