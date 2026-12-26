"""When an agent may move, what it is shown, and what a move leaves behind."""

import threading
from contextlib import suppress
from datetime import timedelta

import pytest
from agents_stage import (
    BUYER_RECORDS,
    SECOND,
    SELLER_RECORDS,
    Spy,
    Stage,
    ask,
    offer,
    say,
)
from conftest import BILL, BUYER_CO, OUTSTANDING, SELLER_CO, TERMS, make_invoice, race

from remit.agents import AgentRunner, Move, MoveKind
from remit.agreement import Role, Side
from remit.erp import StandInErp
from remit.errors import Fault, UpstreamError
from remit.people import Language
from remit.razorpay import SimulatedRazorpay
from remit.rooms import Channel
from remit.settlement import Settlement

QUIET = timedelta(seconds=60)


@pytest.fixture
def stage(tmp_path, clock):
    return Stage(tmp_path / "remit.db", clock)


def test_room_view_holds_only_what_this_side_may_see(stage):
    stage.post(Side.SELLER, Channel.PRIVATE, "seller secret")
    stage.post(Side.BUYER, Channel.PRIVATE, "buyer secret")
    seller, buyer = Spy(say("The bill is open")), Spy()
    runner = stage.runner(seller, buyer)

    runner.step(BILL)
    runner.step(BILL)

    mine, theirs = seller.views[0], buyer.views[0]
    assert (mine.side, mine.my_company, mine.other_company, mine.language) == (
        Side.SELLER,
        SELLER_CO,
        BUYER_CO,
        Language.EN,
    )
    assert (mine.outstanding, mine.records, mine.messages, mine.offer, mine.last_refusal) == (
        OUTSTANDING,
        SELLER_RECORDS,
        (),
        None,
        None,
    )
    assert (theirs.side, theirs.my_company, theirs.other_company, theirs.language) == (
        Side.BUYER,
        BUYER_CO,
        SELLER_CO,
        Language.HI,
    )
    assert theirs.records == BUYER_RECORDS
    assert [m.text for m in theirs.messages] == ["The bill is open"]
    assert "secret" not in repr(mine) + repr(theirs)


def test_empty_room_lets_the_sellers_agent_start(stage):
    seller, buyer = Spy(say("seller first")), Spy(say("buyer first"))

    assert stage.runner(seller, buyer).step(BILL) is True

    assert (stage.agent_sides(), buyer.views) == ([Side.SELLER], [])


def test_ask_people_pauses_only_that_agent_until_its_own_owner_answers_privately(stage, clock):
    stage.post(Side.SELLER, Channel.PRIVATE, "A note from before the question")
    seller = Spy(say("Hello"), ask("May I take less?"), say("Back again"))
    buyer = Spy(say("Hi"), say("Still here"))
    runner = stage.runner(seller, buyer)

    assert [runner.step(BILL) for _ in range(4)] == [True, True, True, False]
    question = stage.private(Side.SELLER)[-1]
    assert (question.role, question.text) == (Role.AGENT, "May I take less?")
    assert stage.private(Side.BUYER) == ()
    assert [m.text for m in stage.room()] == ["Hello", "Hi"]

    # Neither the other side nor its own owner in the room ends the pause.
    stage.post(Side.BUYER, Channel.PRIVATE, "To my own agent")
    stage.post(Side.BUYER)
    stage.post(Side.SELLER)
    clock.now += QUIET
    assert [runner.step(BILL) for _ in range(2)] == [True, False]
    assert stage.room()[-1].text == "Still here"
    assert len(seller.views) == 2

    stage.post(Side.SELLER, Channel.PRIVATE, "Yes, go on")
    assert runner.step(BILL) is True
    assert stage.room()[-1].text == "Back again"


def agree(stage):
    made = stage.agreements.offer(stage.owner(Side.SELLER), TERMS)
    stage.agreements.approve(stage.owner(Side.SELLER), made.id)
    stage.agreements.approve(stage.owner(Side.BUYER), made.id)


def assert_silent(stage, runner, *brains):
    stage.post(Side.BUYER)  # a person speaking does not wake them
    stage.clock.now += QUIET
    assert runner.step(BILL) is False
    assert [brain.views for brain in brains] == [[]] * len(brains)
    assert (stage.agent_sides(), stage.private(Side.SELLER), stage.private(Side.BUYER)) == (
        [],
        (),
        (),
    )


def test_no_agent_moves_on_an_agreed_offer(stage):
    agree(stage)
    seller, buyer = Spy(offer(TERMS)), Spy(say())
    runner = stage.runner(seller, buyer)

    assert_silent(stage, runner, seller, buyer)

    assert runner.step(SECOND) is True  # another bill goes on


def test_no_agent_moves_between_a_failed_close_and_its_retry(stage, clock):
    agree(stage)
    buyer_erp = StandInErp(clock=clock, invoices=[make_invoice(BILL, OUTSTANDING)])
    razorpay = SimulatedRazorpay(clock=clock)
    settlement = Settlement(
        stage.path,
        agreements=stage.agreements,
        seller_erp=stage.erp,
        buyer_erp=buyer_erp,
        razorpay=razorpay,
        clock=clock,
    )
    settlement.advance(BILL, BUYER_CO)
    link = razorpay.fetch_by_reference_id(f"{BILL}-1")
    razorpay.simulate_customer_payment(link.id, link.amount)
    settlement.advance(BILL, BUYER_CO)
    buyer_erp.inject_fault("record_payment", Fault.FAIL_BEFORE_APPLY)
    with pytest.raises(UpstreamError):
        settlement.record_and_close(stage.owner(Side.SELLER))
    seller, buyer = Spy(offer(TERMS)), Spy(say())
    runner = stage.runner(seller, buyer)

    assert_silent(stage, runner, seller, buyer)

    settlement.record_and_close(stage.owner(Side.SELLER))
    assert_silent(stage, runner, seller, buyer)


@pytest.mark.parametrize(
    "move",
    [Move(MoveKind.WAIT), Move(MoveKind.SAY), Move(MoveKind.SAY, "   ")],
    ids=["wait", "empty say", "blank say"],
)
def test_move_with_nothing_to_do_does_nothing(stage, move):
    runner = stage.runner(Spy(move))

    assert runner.step(BILL) is False
    assert runner.step(BILL) is False  # and the finished script waits

    assert (stage.room(), stage.private(Side.SELLER), stage.offered()) == ((), (), None)


@pytest.mark.parametrize("nothing", [Move(MoveKind.WAIT), say("  ")], ids=["wait", "blank say"])
def test_agent_with_nothing_to_do_passes_the_turn_to_the_other(stage, nothing):
    stage.post(Side.BUYER)
    stage.clock.now += QUIET
    runner = stage.runner(Spy(nothing), Spy(say("buyer speaks")))

    assert runner.step(BILL) is True

    assert stage.agent_sides() == [Side.BUYER]


def test_agent_answers_its_own_owner_once_the_room_has_been_quiet(stage, clock):
    runner = stage.runner(Spy(say("First"), say("Second")))
    assert runner.step(BILL) is True
    stage.post(Side.SELLER)  # the last message is its own owner's, after the agent's own
    clock.now += QUIET

    assert runner.step(BILL) is True

    assert stage.room()[-1].text == "Second"


def test_offer_without_words_is_still_made(stage):
    assert stage.runner(Spy(offer(TERMS, ""))).step(BILL) is True

    assert stage.offered().terms == TERMS
    assert stage.room() == ()


class Flaky(Spy):
    """Fails on its first turn, then plays its script."""

    failed = False

    def room_move(self, view):
        if not self.failed:
            self.failed = True
            raise RuntimeError("the model is down")
        return super().room_move(view)


def test_brain_that_raises_leaves_no_half_done_move(stage):
    runner = stage.runner(Flaky(offer(TERMS)))

    with suppress(RuntimeError):
        runner.step(BILL)

    assert (stage.room(), stage.private(Side.SELLER), stage.offered()) == ((), (), None)
    # From another thread, so a lock left held would show.
    assert race(1, lambda _: runner.step(BILL)) == [True]
    assert stage.offered() is not None


def test_the_runner_has_no_way_to_approve():
    assert {name for name in vars(AgentRunner) if not name.startswith("_")} == {"step"}
    assert [kind.name for kind in MoveKind] == ["SAY", "OFFER", "ASK_PEOPLE", "WAIT"]


class Overlap:
    """Holds the first caller briefly and counts how many brains are thinking at once."""

    def __init__(self):
        self._barrier = threading.Barrier(2)
        self._guard = threading.Lock()
        self._inside = 0
        self.most = 0

    def room_move(self, view):
        with self._guard:
            self._inside += 1
            self.most = max(self.most, self._inside)
        with suppress(threading.BrokenBarrierError):
            self._barrier.wait(timeout=0.2)
        with self._guard:
            self._inside -= 1
        return say()


def test_two_steps_at_once_never_move_two_agents_on_one_bill(stage):
    brain = Overlap()
    runner = stage.runner(brain, brain)

    results = race(2, lambda _: runner.step(BILL))

    assert [type(result) for result in results] == [bool, bool]
    assert brain.most == 1
    assert stage.agent_sides() in ([Side.SELLER], [Side.SELLER, Side.BUYER])
