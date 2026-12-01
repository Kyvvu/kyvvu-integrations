"""TODO: implement idempotent setup and restoring uninstall, without CLI imports.

Persist only under ~/.kyvvu/integrations/__name__/. Launch kyvvu-serve from
kyvvu-engine; do not construct a runner or hold task state in a hook.
"""


def main() -> None:
    raise NotImplementedError("Implement setup and uninstall before publishing")
