"""Pricing logic for the demo shop. This is the file the demo PRs change.

It has no feature flag in it: when a PR changes calculate_total, Release
Autopilot wraps the old and new versions behind a flag on the PR branch
(after /approve), so this file only gets flag code through a reviewed PR.
"""

from autopilot_sdk import flag_on

PRICES = {"tea": 4.50, "coffee": 5.00, "mug": 12.00, "beans": 18.00}


class UnknownItem(ValueError):
    pass


def _calculate_total__old(items):
    total = 0.0
    for item in items:
        if item["sku"] not in PRICES:
            raise UnknownItem(item["sku"])
        total += PRICES[item["sku"]] * item["qty"]
    # New: Black Friday - 25% off orders of 50.00 or more, 20% off orders of 30.00 or more.
    if total >= 50:
        total *= 0.75
    elif total >= 30:
        total *= 0.8
    # New: extra discount for small carts, growing as the cart fills up.
    units = sum(item["qty"] for item in items)
    if units < 3:
        total -= total * 0.05 / (3 - units)
    # No extra discount when units == 3
    # Cyber Monday: flat 5.00 off orders of 20.00 or more.
    if total >= 20.0:
        total -= 5.0
    return round(total, 2)


def _calculate_total__new(items):
    categories = {
        "tea": "drinks",
        "coffee": "drinks",
        "mug": "merchandise",
    }
    category_discounts = {
        "drinks": 0.90,
        "merchandise": 0.85,
    }
    total = 0.0
    for item in items:
        if item["sku"] not in PRICES:
            raise UnknownItem(item["sku"])
        line_price = PRICES[item["sku"]] * item["qty"]
        category = categories[item["sku"]]
        total += line_price * category_discounts[category]
    # New: Black Friday - 25% off orders of 50.00 or more, 20% off orders of 30.00 or more.
    if total >= 50:
        total *= 0.75
    elif total >= 30:
        total *= 0.8
    # New: extra discount for small carts, growing as the cart fills up.
    units = sum(item["qty"] for item in items)
    if units < 3:
        total -= total * 0.05 / (3 - units)
    # No extra discount when units == 3
    # Cyber Monday: flat 5.00 off orders of 20.00 or more.
    if total >= 20.0:
        total -= 5.0
    return round(total, 2)


def calculate_total(items):
    """Release Autopilot: runs the new version for users the flag `ap_category_discounts_2` is on for."""
    if flag_on("ap_category_discounts_2"):
        return _calculate_total__new(items)
    return _calculate_total__old(items)
