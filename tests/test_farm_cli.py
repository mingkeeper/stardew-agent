"""The installed farm host drives the installed MCP client against an ephemeral loopback fixture."""

import asyncio
import json
import os
import shutil
import sysconfig

from test_farm_operations import at, building, stack, world


def test_cli_preview_execute_and_restart_verify_exact_shipment(tmp_path):
    asyncio.run(_exercise_cli(tmp_path))


async def _exercise_cli(tmp_path):
    program = shutil.which("stardew-farm", path=sysconfig.get_path("scripts"))
    assert program
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"modules": ["production"], "ship": [{"item_id": "(O)348", "quantity": 2}]}))
    journal = tmp_path / "progress.json"
    bag = stack("(O)348", 5, category="food")
    bin_ = building("shipping", 71, 14, type="Shipping Bin")
    data = world(inventory=[bag], buildings=[bin_])
    requests = []

    async def bridge(reader, writer):
        try:
            request = json.loads(await reader.readline())
            requests.append(request)
            if request["op"] == "farm_details":
                reply = {"schema": 1, "ok": True, "section": request["section"], "seq": len(requests),
                         "session_id": "isolated", "day": 1, "control_epoch": 3, "map_id": "Farm", "data": data}
            else:
                assert request["op"] == "farm_work"
                assert request["target"] == at(71, 14)
                assert request["action_args"] == {"day": 1, "task": "farm_ship", "item_id": "(O)348", "quality": 0,
                    "quantity": 2, "stack": 5, "stack_id": "(O)348-0", "source_slot": 0,
                    "expected_shipped": 0, "building_id": "71,14"}
                if not request["poll"]:
                    bag["quantity"] -= 2
                    data["shipped"] = [{"item_id": "(O)348", "quality": 0, "quantity": 2}]
                    return  # force poll-only recovery in the real server
                reply = {**{field: request[field] for field in ("operation_id", "session_id", "control_epoch", "target")},
                         "schema": 1, "status": "succeeded", "reason": "completed",
                         "after": {"quantity": 2, "shipped": 2, "inventory": 3}}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(bridge, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]

        async def cli(*options):
            process = await asyncio.create_subprocess_exec(program, str(plan), *options, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env={**os.environ, "STARDEW_BRIDGE": "agentcontrol",
                                                     "STARDEW_BRIDGE_PORT": str(port)})
            out, err = await asyncio.wait_for(process.communicate(), timeout=45)
            assert process.returncode == 0, (out.decode(), err.decode())
            return json.loads(out)

        preview = await cli()
        assert preview["next"]["work"]["task"] == "farm_ship" and not journal.exists()
        assert all(request["op"] == "farm_details" for request in requests)
        result = await cli("--execute", str(journal))
        assert result["completed"] == {"farm_ship": 1}
        resumed = await cli("--execute", str(journal))
        assert result == resumed and bag["quantity"] == 3
        writes = [r for r in requests if r["op"] == "farm_work"]
        assert len(writes) == 2 and not writes[0]["poll"] and {**writes[0], "poll": True} == writes[1]
        assert json.loads(journal.read_text())["pending"] is None
        record, = journal.with_name(journal.name + ".jsonl").read_text().splitlines()
        assert json.loads(record)["operation_id"] == writes[0]["operation_id"]
