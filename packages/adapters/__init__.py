"""Adapters. Importing this package registers every adapter in the registry."""

from packages.adapters import cardmarket, tcgcsv  # noqa: F401  (registration side effect)
from packages.adapters.base import REGISTRY, Adapter, PriceRecord, get_adapter

__all__ = ["REGISTRY", "Adapter", "PriceRecord", "get_adapter"]
