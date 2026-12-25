from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from conftest import BILL, BUYER, NOW, SELLER
from hypothesis import given, settings
from hypothesis import strategies as st

from remit import api
from remit.agreement import Side
from remit.errors import InvalidRequestError
from remit.rooms import Channel, Rooms

bursts = st.lists(
    st.tuples(
        st.sampled_from([0.0, 0.5, 1.0, 30.0, 59.5, 60.0, 61.0]),
        st.sampled_from(["kiran", "meera"]),
        st.integers(1, 35),
    ),
    min_size=1,
    max_size=10,
)


@settings(max_examples=150, deadline=None)
@given(steps=bursts)
def test_limiter_allows_an_attempt_only_after_fewer_than_thirty_in_the_last_minute(steps):
    second = [1000.0]
    attempts: list[tuple[str, float]] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(api, "time", SimpleNamespace(monotonic=lambda: second[0]))
        limiter = api._MessageLimit()
        for delta, person, count in steps:
            second[0] += delta
            for _ in range(count):
                recent = sum(who == person and at > second[0] - 60 for who, at in attempts)
                attempts.append((person, second[0]))

                assert limiter.allow(person) is (recent < 30)


unseen = st.text(st.characters(categories=["Cc", "Cf", "Zs", "Zl", "Zp"]), max_size=8)


@settings(max_examples=100, deadline=None)
@given(before=unseen, after=unseen)
def test_unseen_characters_are_refused_alone_and_kept_around_a_letter(before, after):
    with TemporaryDirectory() as folder:
        rooms = Rooms(Path(folder) / "r.db", clock=lambda: NOW)
        with pytest.raises(InvalidRequestError):
            rooms.post(SELLER, Channel.ROOM, before + after)

        text = f"{before}క{after}"

        assert rooms.post(SELLER, Channel.ROOM, text).text == text.strip()
        assert [m.text for m in rooms.messages(BUYER, Channel.ROOM)] == [text.strip()]


posts = st.lists(
    st.tuples(st.sampled_from([SELLER, BUYER]), st.sampled_from(list(Channel))), max_size=12
)


@settings(max_examples=60, deadline=None)
@given(sequence=posts)
def test_a_side_reads_the_room_and_only_its_own_private_channel(sequence):
    with TemporaryDirectory() as folder:
        rooms = Rooms(Path(folder) / "r.db", clock=lambda: NOW)
        seen = {Side.SELLER: 0, Side.BUYER: 0}
        model = []
        for number, (member, channel) in enumerate(sequence):
            posted = rooms.post(member, channel, f"{BILL} {number}")
            model.append(posted)
            for viewer in (SELLER, BUYER):
                mine = channel is Channel.ROOM or member.side is viewer.side
                # A number only moves for what that side may see.
                assert rooms.visible_seq(viewer) == (posted.id if mine else seen[viewer.side])
                seen[viewer.side] = rooms.visible_seq(viewer)

        for viewer in (SELLER, BUYER):
            for channel in Channel:
                assert rooms.messages(viewer, channel) == tuple(
                    m
                    for m in model
                    if m.channel is channel and (channel is Channel.ROOM or m.side is viewer.side)
                )
