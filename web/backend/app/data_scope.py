"""The only newly enabled intraday feed is unadjusted CN-stock 30-minute data."""

MAX_30MIN_TRADING_DAYS = 200


def supports_frequency_scope(frequency: str, market: str, asset_class: str) -> bool:
    return frequency.removeprefix("freq=") != "30min" or (
        market.removeprefix("market=") == "cn" and asset_class.removeprefix("asset_class=") == "stock"
    )
