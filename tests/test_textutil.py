import pytest

from middleware import textutil
from tests.fakes import FakeMessage


def test_split_empty():
    assert textutil.split_for_discord("", 5) == [""]


def test_split_short():
    assert textutil.split_for_discord("abc", 5) == ["abc"]


def test_split_exact_boundary():
    assert textutil.split_for_discord("abcde", 5) == ["abcde"]


def test_split_multi():
    assert textutil.split_for_discord("abcdefg", 3) == ["abc", "def", "g"]


def test_split_long_count():
    parts = textutil.split_for_discord("x" * 4001, 2000)
    assert len(parts) == 3
    assert "".join(parts) == "x" * 4001


async def test_send_chunked_single():
    msg = FakeMessage()
    await textutil.send_chunked(msg, "hello", 2000)
    assert msg.replies == [("hello", None)]
    assert msg.channel.sent == []


async def test_send_chunked_multi():
    msg = FakeMessage()
    await textutil.send_chunked(msg, "a" * 5, 2)
    # first chunk is the reply, the rest go to channel.send
    assert msg.replies[0][0] == "aa"
    assert msg.channel.sent == ["aa", "a"]
