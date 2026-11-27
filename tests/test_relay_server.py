import asyncio
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from socketio.packet import Packet


class RelayServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_neuronavigation_messages_reach_other_clients_without_echo(self):
        relay_path = Path(__file__).resolve().parents[1] / "relay_server.py"
        with (
            patch.object(sys, "argv", [str(relay_path), "0"]),
            patch("nest_asyncio.apply"),
        ):
            relay = runpy.run_path(str(relay_path))

        server = relay["sio"]
        sender = await server.manager.connect("neuronavigation", "/")
        await server.manager.connect("robot", "/")
        await server.manager.connect("controller", "/")

        message = {"topic": "Update coil pose", "data": {"coord": [1.0, 2.0, 3.0]}}
        scheduled = []
        with patch("asyncio.create_task", side_effect=scheduled.append):
            relay["from_neuronavigation"](sender, message)

        with patch.object(server, "_send_eio_packet", new_callable=AsyncMock) as send:
            await asyncio.gather(*scheduled)

        deliveries = [
            (call.args[0], Packet(encoded_packet=call.args[1].data).data)
            for call in send.await_args_list
        ]
        self.assertCountEqual(
            deliveries,
            [
                (recipient, [event, message])
                for recipient in ("robot", "controller")
                for event in ("to_robot", "to_external_controller")
            ],
        )
