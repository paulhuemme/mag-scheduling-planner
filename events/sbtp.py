from decimal import Decimal, ROUND_HALF_UP


def format_sbtp_minutes(minutes):
    """Record decimal hours to one place, rounding halfway values up."""
    value = (Decimal(str(minutes)) / Decimal('60')).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
    return format(value, '.1f')
