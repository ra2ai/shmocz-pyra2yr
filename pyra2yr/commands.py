"""Build commands for direct submission or batching without selecting targets."""

from ra2yrproto import commands_game, ra2yr


def produce_order(
    object_type: ra2yr.ObjectTypeClass,
    action: ra2yr.ProduceAction = ra2yr.PRODUCE_ACTION_BEGIN,
) -> commands_game.ProduceOrder:
    return commands_game.ProduceOrder(object_type=object_type, action=action)
