"""Regression checks for real API filters used by saved search links."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def state(**values):
    defaults = {
        "trade": None,
        "ptype": None,
        "space_min": None,
        "space_max": None,
        "price_min": None,
        "price_max": None,
        "area_ids": [],
        "floor_min": None,
        "floor_max": None,
        "rooms_min": None,
        "rooms_max": None,
        "total_floors_min": None,
        "total_floors_max": None,
        "units_min": None,
        "units_max": None,
        "construct_types": [],
        "deed_types": [],
        "elevator": None,
        "parking": None,
        "warehouse": None,
        "installation": None,
        "luxury": None,
        "ocasion": None,
        "urgent": None,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


def test_optional_parameters_are_absent_by_default() -> None:
    from bot.flows.search import build_api_params

    params = build_api_params(state())
    assert set(params) == {"sort"}


def test_real_parameter_names_and_ranges() -> None:
    from bot.flows.search import build_api_params

    params = build_api_params(
        state(
            trade="خرید",
            ptype="آپارتمان",
            space_min=80,
            price_max=20_000_000_000,
            floor_min=2,
            floor_max=5,
            rooms_min=1,
            total_floors_max=8,
            units_min=1,
            construct_types=["complex", "personal", "complex"],
            deed_types=["sixdong"],
            elevator=True,
            parking=True,
            warehouse=True,
            installation=True,
            luxury=True,
            ocasion=True,
            urgent=True,
        )
    )
    expected = {
        "tradeTypeName": "فروش",
        "buildingTypeName": "مسکونی",
        "propertyTypeName": "آپارتمان",
        "inputs[space][gte]": 80,
        "inputs[totalPrice][lte]": 20_000_000_000,
        "inputs[floor][gte]": 2,
        "inputs[floor][lte]": 5,
        "inputs[room_whole][gte]": 1,
        "inputs[floor_whole][lte]": 8,
        "inputs[unit][gte]": 1,
        "inputs[construct_type]": "complex,personal",
        "inputs[sanad]": "sixdong",
        "inputs[elevator]": "true",
        "inputs[parking]": "true",
        "inputs[warehouse]": "true",
        "inputs[installation]": "true",
        "luxury": "true",
        "ocasion": "true",
        "urgent": "true",
    }
    for key, value in expected.items():
        assert params[key] == value, (key, params.get(key))
    assert "inputs[totalPrice][gte]" not in params
    assert "inputs[room_whole][lte]" not in params

    prepared = requests.Request("GET", "https://example.invalid", params=params).prepare().url
    assert "inputs%5Bconstruct_type%5D=complex%2Cpersonal" in prepared
    assert "ocasion=true" in prepared
    assert "inputs%5Bparking%5D=true" in prepared


def test_link_payload_validation() -> None:
    from apps.web.main import SearchLinkRequest, _search_link_filters

    valid = SearchLinkRequest(
        csrf_token="csrf",
        title="آپارتمان منتخب",
        floor_min=2,
        floor_max=5,
        construct_types=["complex", "personal", "complex"],
        deed_types=["sixdong"],
        elevator=True,
        ocasion=True,
    )
    saved = _search_link_filters(valid, "test_bot")
    assert saved["construct_types"] == ["complex", "personal"]
    assert saved["deed_types"] == ["sixdong"]
    assert saved["elevator"] is True
    assert saved["ocasion"] is True
    assert saved["parking"] is None

    invalid = SearchLinkRequest(csrf_token="csrf", title="نامعتبر", price_min=10, price_max=5)
    try:
        _search_link_filters(invalid, "test_bot")
    except Exception as exc:
        assert "نامعتبر" in str(exc)
    else:
        raise AssertionError("invalid numeric range was accepted")

    false_value = SearchLinkRequest(csrf_token="csrf", title="خاموش", parking=False)
    try:
        _search_link_filters(false_value, "test_bot")
    except Exception as exc:
        assert "خاموش" in str(exc)
    else:
        raise AssertionError("unsupported false boolean was accepted")


def test_link_cache_and_pagination_keep_filters() -> None:
    from core.search_link_cache import _build_filters, filter_version

    filters = {
        "trade": "خرید",
        "ptype": "آپارتمان",
        "area_ids": ["area-a"],
        "floor_min": 2,
        "construct_types": ["tower"],
        "deed_types": ["sixdong"],
        "parking": True,
    }
    first = _build_filters(filters)
    second = _build_filters(filters)
    assert first == second
    assert first["inputs[floor][gte]"] == 2
    assert first["inputs[construct_type]"] == "tower"
    assert first["inputs[sanad]"] == "sixdong"
    assert first["inputs[parking]"] == "true"
    assert first["area"] == "area-a"
    assert filter_version(filters) != filter_version({**filters, "parking": None})


def main() -> None:
    test_optional_parameters_are_absent_by_default()
    test_real_parameter_names_and_ranges()
    test_link_payload_validation()
    test_link_cache_and_pagination_keep_filters()
    print("SEARCH_LINK_FILTERS: PASS optional ranges construction deed booleans cache pagination")


if __name__ == "__main__":
    main()
