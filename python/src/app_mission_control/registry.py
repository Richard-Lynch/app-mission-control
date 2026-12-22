"""Every module the app serves, in the order clients list them. ``make module`` adds new ones.

Seeded by template-core: yours.
"""

from app_mission_control.module import Module
from app_mission_control.modules.hello.module import (
    build_module as build_hello,
)

# module:imports (`make module` adds an import above this line)


def build_modules() -> tuple[Module, ...]:
    """Build every module with its real adapters."""
    return (
        build_hello(),
        # module:modules (`make module` adds a call above this line)
    )
