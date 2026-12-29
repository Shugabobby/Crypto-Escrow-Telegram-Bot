import asyncio
from decimal import Decimal

from imports.utils import log_message
from imports.wallet_utils import escrow_balance


async def escrow_balance_display(details) -> str:
    override = details.get('displayBalanceOverride')
    actual = None
    try:
        actual = await asyncio.to_thread(escrow_balance, details['ourAddress'], details['currency'])
    except Exception as error:
        log_message(f"Balance check failed for {details['ourAddress']}: {error}", "error_log", True)

    if override is not None:
        display = Decimal(str(override)).normalize()
        if actual is None:
            return f"{display:f} (admin display override; on-chain balance unavailable)"
        return f"{display:f} (admin display override; actual on-chain: {actual.normalize():f})"
    if actual is None:
        return "could not be checked"
    return f"{actual.normalize():f}"
