import uuid
from decimal import Decimal

import pytest
from app.core.settings import Settings
from app.db.models.llm import LlmCall
from app.db.session import make_engine, make_session_factory
from app.llm.usage import LlmCallRecord, UsageRecorder
from sqlalchemy import delete, select

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_recorder_writes_row_as_app_role_without_prompt_text() -> None:
    engine = make_engine(Settings())
    factory = make_session_factory(engine)
    run_id = uuid.uuid4()
    try:
        await UsageRecorder(factory)(
            LlmCallRecord(
                node="plan",
                alias="planner",
                provider="groq",
                model="groq/x",
                status="ok",
                input_tokens=1200,
                output_tokens=300,
                latency_ms=850,
                http_status=200,
                est_cost_usd=Decimal("0.000609"),
                run_id=str(run_id),
                prompt_name="planner.plan",
                prompt_version="v1",
            )
        )
        async with factory() as session:
            row = (
                await session.execute(select(LlmCall).where(LlmCall.run_id == run_id))
            ).scalar_one()
        assert (row.alias, row.status, row.input_tokens, row.est_cost_usd) == (
            "planner",
            "ok",
            1200,
            Decimal("0.000609"),
        )
        assert row.prompt_version == "v1"
        columns = {c.name for c in LlmCall.__table__.columns}
        assert not {"prompt", "messages", "content", "response"} & columns
    finally:
        async with factory() as session:  # integration tests share the dev database: clean up
            await session.execute(delete(LlmCall).where(LlmCall.run_id == run_id))
            await session.commit()
        await engine.dispose()
