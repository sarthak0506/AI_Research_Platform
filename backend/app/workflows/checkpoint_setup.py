"""Create or migrate the LangGraph checkpoint tables (run by the one-shot ``migrate`` service)."""

import asyncio

from app.core.settings import get_settings
from app.workflows.graph import open_checkpointer


async def main() -> None:
    async with open_checkpointer(get_settings(), role="app_migrator") as saver:
        await saver.setup()
    print("langgraph checkpoint tables ready")


if __name__ == "__main__":
    asyncio.run(main())
