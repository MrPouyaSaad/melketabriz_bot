"""Repeatable additive migration: never alters existing operational rows."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.db import engine
from core.models import CatalogSettings, PropertyCatalog


def main():
    for model in (CatalogSettings, PropertyCatalog):
        model.__table__.create(engine, checkfirst=True)
    print("PROPERTY_CATALOG_MIGRATION: PASS (two additive tables)")


if __name__ == "__main__":
    main()
