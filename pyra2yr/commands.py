"""Build commands for direct submission or batching without selecting targets."""

from ra2yrproto import commands_game, commands_yr, ra2yr


def produce_order(
    object_type: ra2yr.ObjectTypeClass,
    action: ra2yr.ProduceAction = ra2yr.PRODUCE_ACTION_BEGIN,
) -> commands_game.ProduceOrder:
    return commands_game.ProduceOrder(object_type=object_type, action=action)


def special_place(power: ra2yr.ObjectTypeClass, x: int, y: int) -> commands_yr.AddEvent:
    """Target the center of a map cell. Confirm execution in later game state."""
    location = ra2yr.Coordinates(x=x * 256 + 128, y=y * 256 + 128)
    return commands_yr.AddEvent(
        event=ra2yr.Event(
            event_type=ra2yr.NETWORK_EVENT_SpecialPlace,
            special_place=ra2yr.Event.SpecialPlace(
                id=power.array_index, location=location
            ),
        )
    )
