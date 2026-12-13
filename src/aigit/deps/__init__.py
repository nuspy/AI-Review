"""Controllo delle librerie: inventario da manifest/lockfile, fonti di vulnerabilita', stato persistente."""
from .checker import check_dependencies, DepResult  # noqa: F401
from .inventory import Dependency, inventory  # noqa: F401
