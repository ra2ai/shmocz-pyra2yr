from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from ra2yrproto import commands_game, commands_yr, ra2yr

from pyra2yr.commands import special_place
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

    def test_special_place_uses_type_slot_and_cell_center(self):
        power = ra2yr.ObjectTypeClass(
            type=ra2yr.ABSTRACT_TYPE_SUPERWEAPONTYPE,
            array_index=19,
            super_weapon_type=ra2yr.SUPER_WEAPON_TYPE_ForceShield,
        )
        cmd = special_place(power, 3, 5)
        self.assertIsInstance(cmd, commands_yr.AddEvent)
        self.assertEqual(cmd.event.event_type, ra2yr.NETWORK_EVENT_SpecialPlace)
        self.assertEqual(cmd.event.special_place.id, 19)
        self.assertEqual(
            cmd.event.special_place.location, ra2yr.Coordinates(x=896, y=1408)
        )
