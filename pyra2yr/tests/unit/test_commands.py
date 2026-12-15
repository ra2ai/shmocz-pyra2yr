from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from ra2yrproto import commands_game, ra2yr

from pyra2yr.manager import ManagerUtil


class CommandTest(IsolatedAsyncioTestCase):
    async def test_production_actions(self):
        manager = AsyncMock()
        util = ManagerUtil(manager)
        ship = ra2yr.ObjectTypeClass(
            type=ra2yr.ABSTRACT_TYPE_UNITTYPE, array_index=7, naval=True
        )
        await util.produce_order(ship)
        manager.run_command.assert_awaited_with(
            commands_game.ProduceOrder(
                object_type=ship, action=ra2yr.PRODUCE_ACTION_BEGIN
            )
        )
        for action in (ra2yr.PRODUCE_ACTION_HOLD, ra2yr.PRODUCE_ACTION_CANCEL):
            await util.produce_order(ship, action)
            manager.run_command.assert_awaited_with(
                commands_game.ProduceOrder(object_type=ship, action=action)
            )
