from app.workflows.budget import RunBudget
from app.workflows.config import Caps, RunLimits, SourceLimits

QUICK = RunLimits(
    sub_questions=3,
    sources=SourceLimits(initial_cap=6, extra_for_gaps=0),
    max_pages_fetched=12,
    tokens=Caps(typical=40000, hard_cap=60000),
    llm_calls=Caps(typical=10, hard_cap=15),
    wall_clock_limit_s=300,
)


def test_exhausted_reports_the_first_limit_reached() -> None:
    assert RunBudget(QUICK, 3, 10_000, 30).exhausted() is None
    assert RunBudget(QUICK, 15, 10_000, 30).exhausted() == "llm_call_cap"
    assert RunBudget(QUICK, 3, 60_000, 30).exhausted() == "token_cap"
    assert RunBudget(QUICK, 3, 10_000, 300).exhausted() == "wall_clock_limit"


def test_can_afford_keeps_room_for_what_follows() -> None:
    budget = RunBudget(QUICK, 8, 40_000, 200)
    assert budget.can_afford(calls=7, tokens=20_000, seconds=60)
    assert not budget.can_afford(calls=8, tokens=1_000)  # 16 > 15 calls
    assert not budget.can_afford(calls=1, tokens=20_001)
    assert not budget.can_afford(calls=1, tokens=1, seconds=100)  # 100 s left: not enough


def test_warning_carries_the_numbers() -> None:
    warning = RunBudget(QUICK, 4, 30_000, 12.34).as_warning("token_cap", "evidence_list_report")
    assert warning == {
        "code": "budget_warning",
        "reason": "token_cap",
        "action": "evidence_list_report",
        "llm_calls": 4,
        "tokens": 30_000,
        "elapsed_s": 12.3,
    }
