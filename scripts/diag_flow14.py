"""诊断：实例14 为何在第二轮 HR 审核通过后仍回 hr-review。"""
import asyncio
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.services.approval_routing import next_node_key


async def main():
    engine = create_async_engine(get_settings().DATABASE_URL)
    async with engine.connect() as conn:
        ver_def = (await conn.execute(text(
            "SELECT definition FROM flow_template_version "
            "WHERE template_id=1 AND published=true ORDER BY version DESC LIMIT 1"
        ))).scalar_one()
        nodes = ver_def["nodes"]
        print("published branches:", json.dumps(
            [n.get("branches") for n in nodes if n.get("type") == "condition"],
            ensure_ascii=False))
        print("after hr-review (no days):", next_node_key(nodes, "hr-review", {}))
        print("after hr-review (days=5):", next_node_key(nodes, "hr-review", {"days": 5}))
    await engine.dispose()


asyncio.run(main())
